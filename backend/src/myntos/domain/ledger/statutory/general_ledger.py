"""Hovedbok (General Ledger / kontospesifikasjon) computation and data types."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger.chart import OPENING_JOURNAL_ID
from myntos.domain.ledger.errors import AccountNotFoundError, InvalidReportPeriodError
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    Party,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.statutory.common import ZERO, _record_sort_key, _to_decimal


@dataclass(frozen=True)
class GeneralLedgerLine:
    transaction_date: date
    voucher_id: int
    voucher_no: str
    journal: str
    description: str
    party_name: str | None
    tax_code: str | None
    debit: Decimal
    credit: Decimal
    running_balance: Decimal


@dataclass(frozen=True)
class GeneralLedgerAccount:
    account_number: str
    description: str
    account_type: AccountType
    opening_balance: Decimal
    period_debit: Decimal
    period_credit: Decimal
    closing_balance: Decimal
    lines: tuple[GeneralLedgerLine, ...]


@dataclass(frozen=True)
class GeneralLedger:
    start_date: date
    end_date: date
    account_filter: str | None
    accounts: tuple[GeneralLedgerAccount, ...]
    total_debit: Decimal
    total_credit: Decimal
    line_count: int


async def general_ledger(
    db: AsyncSession,
    *,
    company: Company,
    start_date: date,
    end_date: date,
    account_number: str | None = None,
) -> GeneralLedger:
    """Compute Hovedbok (kontospesifikasjon, bokføringsloven § 5 første ledd nr. 2).

    Lists every account with an opening balance or posted lines in
    ``[start_date, end_date]`` (or the single requested ``account_number``, even
    when empty), with chronological posted lines and running balance.
    """
    if start_date > end_date:
        raise InvalidReportPeriodError("fra-dato kan ikke være etter til-dato")

    account_filter = (account_number or "").strip() or None
    if account_filter is not None and "\x00" in account_filter:
        # PostgreSQL rejects NUL bytes in UTF-8 text parameters with DataError;
        # guard direct non-HTTP callers before binding into the query.
        safe_filter = account_filter.replace("\x00", "").strip()
        raise AccountNotFoundError(f"kontoplanen har ingen konto {safe_filter}")
    account_query = select(Account).where(Account.company_id == company.id)
    if account_filter:
        account_query = account_query.where(Account.account_number == account_filter)
    accounts = list(await db.scalars(account_query.order_by(Account.account_number)))
    if account_filter and not accounts:
        raise AccountNotFoundError(f"kontoplanen har ingen konto {account_filter}")

    if not accounts:
        return GeneralLedger(
            start_date=start_date,
            end_date=end_date,
            account_filter=account_filter,
            accounts=(),
            total_debit=ZERO,
            total_credit=ZERO,
            line_count=0,
        )

    # Only bind an account_id filter when narrowed to a single account; when
    # reading the whole ledger, Account.company_id == company.id already scopes
    # the join and avoids hitting SQLite bind-parameter limits on large charts.
    single_account_filter = (
        (TransactionLine.account_id == accounts[0].id,) if account_filter is not None else ()
    )

    year_start = date(start_date.year, 1, 1)

    # Opening balances: balance accounts take all lines < start_date plus IB on
    # start_date; P&L accounts take same-year lines < start_date (non-IB).
    prior_net: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for acc_id, debit, credit in await db.execute(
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
            *single_account_filter,
            Transaction.transaction_date < year_start,
        )
        .group_by(TransactionLine.account_id)
    ):
        prior_net[acc_id] = _to_decimal(debit) - _to_decimal(credit)

    ytd_before_net: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for acc_id, debit, credit in await db.execute(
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
            *single_account_filter,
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
        ytd_before_net[acc_id] = _to_decimal(debit) - _to_decimal(credit)

    # Fetch chronological lines in [start_date, end_date], excluding IB on start_date.
    raw_lines = (
        await db.execute(
            select(
                TransactionLine.account_id,
                Transaction.transaction_date,
                Transaction.id,
                Transaction.transaction_id,
                Journal.journal_id,
                Transaction.description,
                TransactionLine.description,
                TransactionLine.record_id,
                TransactionLine.id,
                TransactionLine.debit,
                TransactionLine.credit,
                Party.name,
                TaxCode.code,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(Account, Account.id == TransactionLine.account_id)
            .outerjoin(
                Party,
                (Party.id == TransactionLine.party_id) & (Party.company_id == company.id),
            )
            .outerjoin(
                TaxCode,
                (TaxCode.id == TransactionLine.tax_code_id) & (TaxCode.company_id == company.id),
            )
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Transaction.posted_at.is_not(None),
                *single_account_filter,
                Transaction.transaction_date >= start_date,
                Transaction.transaction_date <= end_date,
                ~(
                    (Journal.journal_id == OPENING_JOURNAL_ID)
                    & (Transaction.transaction_date == start_date)
                ),
            )
            .order_by(Transaction.transaction_date, Transaction.id, TransactionLine.id)
        )
    ).all()

    by_account: dict[
        int,
        list[
            tuple[
                date,
                int,
                str,
                str,
                str,
                str | None,
                str | None,
                Decimal,
                Decimal,
                tuple[int, str],
                int,
            ]
        ],
    ] = defaultdict(list)
    for (
        acc_id,
        tx_date,
        tx_pk,
        voucher_no,
        journal_code,
        tx_desc,
        line_desc,
        record_id,
        line_pk,
        debit,
        credit,
        party_name,
        tax_code,
    ) in raw_lines:
        text = (line_desc or "").strip() or (tx_desc or "").strip()
        by_account[acc_id].append(
            (
                tx_date,
                int(tx_pk),
                str(voucher_no),
                str(journal_code),
                text,
                str(party_name) if party_name is not None else None,
                str(tax_code) if tax_code is not None else None,
                _to_decimal(debit),
                _to_decimal(credit),
                _record_sort_key(record_id),
                int(line_pk),
            )
        )

    gl_accounts: list[GeneralLedgerAccount] = []
    total_debit = ZERO
    total_credit = ZERO
    total_lines = 0

    for account in accounts:
        opening = (
            prior_net[account.id] + ytd_before_net[account.id]
            if account.account_type.is_balance_account
            else ytd_before_net[account.id]
        )
        entries = sorted(
            by_account.get(account.id, []),
            key=lambda item: (item[0], item[1], item[9], item[10]),
        )
        if not account_filter and opening == ZERO and not entries:
            continue

        running = opening
        p_deb = ZERO
        p_cred = ZERO
        built_lines: list[GeneralLedgerLine] = []
        for (
            tx_date,
            tx_pk,
            voucher_no,
            journal_code,
            text,
            party_name,
            tax_code,
            debit,
            credit,
            _,
            _,
        ) in entries:
            running += debit - credit
            p_deb += debit
            p_cred += credit
            built_lines.append(
                GeneralLedgerLine(
                    transaction_date=tx_date,
                    voucher_id=tx_pk,
                    voucher_no=voucher_no,
                    journal=journal_code,
                    description=text,
                    party_name=party_name,
                    tax_code=tax_code,
                    debit=debit,
                    credit=credit,
                    running_balance=running,
                )
            )

        total_debit += p_deb
        total_credit += p_cred
        total_lines += len(built_lines)
        gl_accounts.append(
            GeneralLedgerAccount(
                account_number=account.account_number,
                description=account.description,
                account_type=account.account_type,
                opening_balance=opening,
                period_debit=p_deb,
                period_credit=p_cred,
                closing_balance=opening + p_deb - p_cred,
                lines=tuple(built_lines),
            )
        )

    return GeneralLedger(
        start_date=start_date,
        end_date=end_date,
        account_filter=account_filter,
        accounts=tuple(gl_accounts),
        total_debit=total_debit,
        total_credit=total_credit,
        line_count=total_lines,
    )

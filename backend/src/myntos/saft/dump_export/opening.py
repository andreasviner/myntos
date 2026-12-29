"""Derived per-year GL & party opening balances for portable regnskap dumps.

Mirrors :func:`myntos.saft.service.load` so Year 2+ carried-forward balances
and single-year exports carry exact opening balances in ``data/kontoplan.json``,
``data/parter.json``, and ``rapporter/{year}/saldobalanse_{year}.csv`` even
though Myntos posts opening balances as ``IB`` vouchers rather than writing
``account_opening_balance`` rows.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger.chart import OPENING_JOURNAL_ID
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    Party,
    Transaction,
    TransactionLine,
)
from myntos.saft.dump_export.common import ZERO
from myntos.saft.opening_import import EQUITY_ACCOUNT


@dataclass(frozen=True)
class DerivedDumpOpenings:
    """Opening net balances (debit minus credit) per year for GL accounts and parties."""

    account_by_year: dict[tuple[int, str], Decimal]
    party_by_year: dict[tuple[int, int], Decimal]


async def _gl_movements(
    db: AsyncSession,
    company: Company,
    *,
    from_year: int | None,
    to_year: int,
    opening: bool | None = None,
) -> dict[int, Decimal]:
    stmt = (
        select(
            TransactionLine.account_id,
            func.coalesce(func.sum(TransactionLine.debit), 0),
            func.coalesce(func.sum(TransactionLine.credit), 0),
        )
        .join(Transaction, TransactionLine.transaction_pk == Transaction.id)
        .join(Journal, Transaction.journal_id == Journal.id)
        .where(
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.financial_year <= to_year,
        )
        .group_by(TransactionLine.account_id)
    )
    if from_year is not None:
        stmt = stmt.where(Transaction.financial_year >= from_year)
    if opening is True:
        stmt = stmt.where(Journal.journal_id == OPENING_JOURNAL_ID)
    elif opening is False:
        stmt = stmt.where(Journal.journal_id != OPENING_JOURNAL_ID)
    rows = await db.execute(stmt)
    return {
        int(acc_id): Decimal(str(debit)) - Decimal(str(credit)) for acc_id, debit, credit in rows
    }


async def _party_movements(
    db: AsyncSession,
    company: Company,
    *,
    from_year: int | None,
    to_year: int,
    opening: bool | None = None,
) -> dict[tuple[int, int], Decimal]:
    stmt = (
        select(
            TransactionLine.party_id,
            TransactionLine.account_id,
            func.coalesce(func.sum(TransactionLine.debit), 0),
            func.coalesce(func.sum(TransactionLine.credit), 0),
        )
        .join(Transaction, TransactionLine.transaction_pk == Transaction.id)
        .join(Journal, Transaction.journal_id == Journal.id)
        .where(
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.financial_year <= to_year,
            TransactionLine.party_id.is_not(None),
        )
        .group_by(TransactionLine.party_id, TransactionLine.account_id)
    )
    if from_year is not None:
        stmt = stmt.where(Transaction.financial_year >= from_year)
    if opening is True:
        stmt = stmt.where(Journal.journal_id == OPENING_JOURNAL_ID)
    elif opening is False:
        stmt = stmt.where(Journal.journal_id != OPENING_JOURNAL_ID)
    rows = await db.execute(stmt)
    return {
        (int(party_id), int(acc_id)): Decimal(str(debit)) - Decimal(str(credit))
        for party_id, acc_id, debit, credit in rows
        if party_id is not None
    }


async def derive_dump_openings(
    db: AsyncSession,
    *,
    company: Company,
    fiscal_years: Sequence[int],
    accounts: Sequence[Account],
    parties: Sequence[Party],
) -> DerivedDumpOpenings:
    """Derive carried-forward GL and party opening balances for each year in ``fiscal_years``."""
    account_by_year: dict[tuple[int, str], Decimal] = {}
    party_by_year: dict[tuple[int, int], Decimal] = {}
    if not fiscal_years:
        return DerivedDumpOpenings(account_by_year=account_by_year, party_by_year=party_by_year)

    stored_acc_years: dict[int, dict[int, Decimal]] = {}
    for acc in accounts:
        for ob in acc.opening_balances:
            stored_acc_years.setdefault(ob.financial_year, {})[acc.id] = (
                ob.opening_debit - ob.opening_credit
            )

    stored_party_years: dict[int, dict[int, Decimal]] = {}
    for party in parties:
        for pob in party.opening_balances:
            stored_party_years.setdefault(pob.financial_year, {})[party.id] = (
                pob.opening_debit - pob.opening_credit
            )

    stored_acc_year_list = sorted(stored_acc_years)
    stored_party_year_list = sorted(stored_party_years)

    equity_acc = next((a for a in accounts if a.account_number == EQUITY_ACCOUNT), None)
    if equity_acc is None:
        equity_acc = next(
            (a for a in accounts if any(g.grouping_code == EQUITY_ACCOUNT for g in a.groupings)),
            None,
        )
    if equity_acc is None:
        equity_acc = next(
            (a for a in accounts if a.account_type is AccountType.EGENKAPITAL),
            None,
        )

    for fy in fiscal_years:
        acc_base_year = max((y for y in stored_acc_year_list if y <= fy), default=None)
        party_base_year = max((y for y in stored_party_year_list if y <= fy), default=None)
        stored_acc = stored_acc_years.get(acc_base_year, {}) if acc_base_year is not None else {}
        stored_party = (
            stored_party_years.get(party_base_year, {}) if party_base_year is not None else {}
        )

        earlier: dict[int, Decimal] = {}
        if acc_base_year is None or acc_base_year < fy:
            earlier = await _gl_movements(db, company, from_year=acc_base_year, to_year=fy - 1)

        party_earlier: dict[tuple[int, int], Decimal] = {}
        if party_base_year is None or party_base_year < fy:
            party_earlier = await _party_movements(
                db, company, from_year=party_base_year, to_year=fy - 1
            )

        brought_in = await _gl_movements(db, company, from_year=fy, to_year=fy, opening=True)
        party_brought_in = await _party_movements(
            db, company, from_year=fy, to_year=fy, opening=True
        )
        for acc_id, delta in brought_in.items():
            earlier[acc_id] = earlier.get(acc_id, ZERO) + delta
        for key, delta in party_brought_in.items():
            party_earlier[key] = party_earlier.get(key, ZERO) + delta

        undisposed = ZERO
        year_acc_openings: dict[str, Decimal] = {}
        for acc in accounts:
            moved = earlier.get(acc.id, ZERO)
            if acc.account_type.is_balance_account:
                net_ob = stored_acc.get(acc.id, ZERO) + moved
                if net_ob != ZERO:
                    year_acc_openings[acc.account_number] = net_ob
            else:
                undisposed += moved

        if undisposed != ZERO and equity_acc is not None:
            eq_num = equity_acc.account_number
            new_eq = year_acc_openings.get(eq_num, ZERO) + undisposed
            if new_eq != ZERO:
                year_acc_openings[eq_num] = new_eq
            else:
                year_acc_openings.pop(eq_num, None)

        for acc_num, net_ob in year_acc_openings.items():
            account_by_year[(fy, acc_num)] = net_ob

        for party in parties:
            base_p = stored_party.get(party.id, ZERO)
            moved_p = party_earlier.get((party.id, party.balance_account_id), ZERO)
            net_p = base_p + moved_p
            if net_p != ZERO:
                party_by_year[(fy, party.id)] = net_p

    return DerivedDumpOpenings(account_by_year=account_by_year, party_by_year=party_by_year)

"""Company-scoped ledger pre-checks for duplicate detection and subledger balance parity."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import (
    CREDIT_CARD_ACCOUNT,
    OPENING_JOURNAL_ID,
    RECEIVABLES_ACCOUNT,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO, quantize_money

from .constants import _name_key


class _PartyIndex:
    """Company-scoped party lookup shared by bulk-import preview and booking.

    Matches by ``(party_type, orgnr)`` first. When a row carries an explicit
    ``orgnr`` and no exact ``orgnr`` match exists, a same-name fallback is only
    allowed onto an existing or same-batch planned party that has *no* ``orgnr``
    yet, never onto a party registered under a different ``orgnr``, which
    would silently attribute the voucher and SAF-T subledger to the wrong legal
    entity.
    """

    def __init__(self, parties: Sequence[Party]) -> None:
        self._by_orgnr: dict[tuple[PartyType, str], Party] = {}
        self._by_name: dict[tuple[PartyType, str], list[Party]] = {}
        self._planned_by_orgnr: dict[tuple[PartyType, str], str] = {}
        self._planned_by_name: dict[tuple[PartyType, str], list[tuple[str, str | None]]] = {}
        for party in parties:
            self.record_created(party)

    def match_live(
        self,
        party_type: PartyType,
        *,
        name: str,
        orgnr: str | None,
    ) -> Party | None:
        if orgnr is not None:
            exact = self._by_orgnr.get((party_type, orgnr))
            if exact is not None:
                return exact
            if name:
                for candidate in self._by_name.get((party_type, _name_key(name)), ()):
                    if candidate.orgnr is None:
                        return candidate
            return None
        if name:
            matches = self._by_name.get((party_type, _name_key(name)))
            if matches:
                return matches[0]
        return None

    def match_preview_name(
        self,
        party_type: PartyType,
        *,
        name: str,
        orgnr: str | None,
    ) -> str | None:
        live = self.match_live(party_type, name=name, orgnr=orgnr)
        if live is not None:
            return live.name
        if orgnr is not None:
            planned_exact = self._planned_by_orgnr.get((party_type, orgnr))
            if planned_exact is not None:
                return planned_exact
            if name:
                for planned_name, planned_orgnr in self._planned_by_name.get(
                    (party_type, _name_key(name)), ()
                ):
                    if planned_orgnr is None:
                        return planned_name
            return None
        if name:
            planned_matches = self._planned_by_name.get((party_type, _name_key(name)))
            if planned_matches:
                return planned_matches[0][0]
        return None

    def record_planned(
        self,
        party_type: PartyType,
        *,
        name: str,
        orgnr: str | None,
    ) -> None:
        if orgnr is not None:
            self._planned_by_orgnr.setdefault((party_type, orgnr), name)
        self._planned_by_name.setdefault((party_type, _name_key(name)), []).append((name, orgnr))

    def record_created(self, party: Party) -> None:
        if party.orgnr:
            self._by_orgnr.setdefault((party.party_type, party.orgnr), party)
        self._by_name.setdefault((party.party_type, _name_key(party.name)), []).append(party)


async def _existing_cashflow_signatures(
    db: AsyncSession,
    *,
    company: Company,
    dates: set[date],
) -> set[tuple[date, CashFlowDirection, Decimal, str]]:
    """Return ``(date, direction, gross_amount, lowered_desc)`` for existing standing vouchers."""
    if not dates:
        return set()
    txs = list(
        await db.scalars(
            select(Transaction)
            .join(Journal, Transaction.journal_id == Journal.id)
            .where(
                Journal.company_id == company.id,
                Journal.journal_id != OPENING_JOURNAL_ID,
                Transaction.posted_at.is_not(None),
                Transaction.transaction_date.in_(dates),
                Transaction.reverses_transaction_pk.is_(None),
            )
            .options(selectinload(Transaction.lines))
        )
    )
    if not txs:
        return set()
    tx_ids = [tx.id for tx in txs]
    reversed_ids = set(
        await db.scalars(
            select(Transaction.reverses_transaction_pk)
            .join(Journal, Transaction.journal_id == Journal.id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.reverses_transaction_pk.in_(tx_ids),
            )
        )
    )
    bank_accounts = set(
        await db.scalars(
            select(Account.id).where(
                Account.company_id == company.id,
                Account.is_bank_account.is_(True) | Account.account_number.in_(("1900", "1920")),
            )
        )
    )
    card_account_ids = set(
        await db.scalars(
            select(Account.id).where(
                Account.company_id == company.id,
                Account.account_number == CREDIT_CARD_ACCOUNT,
            )
        )
    )
    sigs: set[tuple[date, CashFlowDirection, Decimal, str]] = set()
    for tx in txs:
        if tx.id in reversed_ids:
            continue
        cash_delta = ZERO
        has_cash_line = False
        for line in tx.lines:
            if line.account_id in bank_accounts:
                has_cash_line = True
                cash_delta += line.debit - line.credit
        if not has_cash_line and card_account_ids:
            for line in tx.lines:
                if line.account_id in card_account_ids:
                    has_cash_line = True
                    cash_delta += line.debit - line.credit
        if not has_cash_line or cash_delta == ZERO:
            continue
        direction = CashFlowDirection.INN if cash_delta > ZERO else CashFlowDirection.UT
        sigs.add(
            (
                tx.transaction_date,
                direction,
                quantize_money(abs(cash_delta)),
                _name_key(tx.description),
            )
        )
    return sigs


async def _unallocated_subledger_balance(
    db: AsyncSession,
    *,
    company: Company,
    account_id: int,
    account_number: str,
) -> Decimal:
    """Open unallocated (``party_id IS NULL``) balance on 1500 (Dr-Cr) or 2400 (Cr-Dr).

    Mirrors ``ledger.service.allocation._unallocated_subledger_balance`` so bulk
    import preview enforces the exact same counterparty requirement on 1500/2400
    settlement rows as live booking.
    """
    row = (
        await db.execute(
            select(
                func.coalesce(func.sum(TransactionLine.debit), ZERO),
                func.coalesce(func.sum(TransactionLine.credit), ZERO),
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                TransactionLine.account_id == account_id,
                TransactionLine.party_id.is_(None),
            )
        )
    ).one()
    debit = Decimal(str(row[0]))
    credit = Decimal(str(row[1]))
    if account_number == RECEIVABLES_ACCOUNT:
        return quantize_money(debit - credit)
    return quantize_money(credit - debit)

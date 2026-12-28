"""Opening GL cash account balances, and the stored balances of connected bank accounts."""

from __future__ import annotations

from collections.abc import Collection
from datetime import date
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import OSLO, as_utc, utc_now
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankPaymentInstruction,
)
from myntos.domain.ledger import kontoplan
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    CompanyBankAccount,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ORE, ZERO, quantize_money
from myntos.domain.likviditet.service.types import (
    _ACTIVE_CONSENT_STATUSES,
    _FINAL_PSD2_PAYMENT_STATUSES,
    CashAccountBalance,
    LiveBankAccountSnapshot,
    _to_decimal,
)
from myntos.integrations import open_banking


async def _opening_cash_accounts(
    db: AsyncSession, company: Company, as_of: date
) -> tuple[Decimal, tuple[CashAccountBalance, ...]]:
    """Derive current cash balance across 1920, 1900, 19xx asset accounts, and bank accounts."""
    cash_clause = or_(
        kontoplan.bank_accounts_clause(),
        (Account.account_type == AccountType.EIENDEL) & Account.account_number.like("19%"),
    )
    accounts = list(
        await db.scalars(
            select(Account)
            .where(Account.company_id == company.id, cash_clause)
            .order_by(Account.account_number)
        )
    )
    if not accounts:
        return ZERO, ()

    account_ids = [acc.id for acc in accounts]
    balance_by_id: dict[int, Decimal] = {}
    rows = (
        await db.execute(
            select(
                TransactionLine.account_id,
                func.coalesce(func.sum(TransactionLine.debit), 0),
                func.coalesce(func.sum(TransactionLine.credit), 0),
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.transaction_date <= as_of,
                TransactionLine.account_id.in_(account_ids),
            )
            .group_by(TransactionLine.account_id)
        )
    ).all()
    for acc_id, raw_debit, raw_credit in rows:
        balance_by_id[int(acc_id)] = _to_decimal(raw_debit) - _to_decimal(raw_credit)

    breakdown: list[CashAccountBalance] = []
    total = ZERO
    for acc in accounts:
        bal = balance_by_id.get(acc.id, ZERO)
        total += bal
        if bal != ZERO or acc.account_number in kontoplan.PAYMENT_ACCOUNTS or acc.is_bank_account:
            breakdown.append(
                CashAccountBalance(
                    account_number=acc.account_number,
                    description=acc.description,
                    balance=bal,
                )
            )
    return quantize_money(total), tuple(breakdown)


async def _direct_bank_accounts(
    db: AsyncSession, company: Company, *, already_counted: Collection[int]
) -> tuple[LiveBankAccountSnapshot, ...]:
    """The accounts a direct bank connection delivers for, with their last known balance.

    ``already_counted`` are those PSD2 gives a balance for: the same account can be connected
    both ways, and its money must only be counted once.
    """
    delivered = await bank_service.direct_connections_by_account(db, [company.id])
    connections = delivered.get(company.id, {})
    if not connections:
        return ()
    numbers = {
        row.id: row.account
        for row in await db.execute(
            select(CompanyBankAccount.id, CompanyBankAccount.account).where(
                CompanyBankAccount.company_id == company.id
            )
        )
    }
    sources = await bank_service.bank_account_sources(db, company=company, include_psd2=False)
    return tuple(
        LiveBankAccountSnapshot(
            connected_account_id=None,
            name=source.source_name,
            account=numbers.get(source.bank_account_id),
            currency="NOK",
            booked_balance=source.balance,
            available_balance=None,
            balance_fetched_at=None,
            last_synced_at=connections[source.bank_account_id].last_synced_at,
            consent_status=None,
            balance_date=source.balance_date,
            bank_account_id=source.bank_account_id,
        )
        for source in sources
        if source.bank_account_id in connections
        and source.bank_account_id not in already_counted
        and source.balance is not None
    )


def _live_totals(
    accounts: Collection[LiveBankAccountSnapshot],
) -> tuple[Decimal | None, Decimal | None]:
    """The booked and the available total in NOK, each ``None`` when no bank gave one.

    An account whose bank only gives the booked balance counts with that in the available
    total too, so its money is not left out next to accounts that have both.
    """
    nok = [account for account in accounts if account.currency == "NOK"]
    booked = [a.booked_balance for a in nok if a.booked_balance is not None]
    usable = [
        balance
        for a in nok
        if (balance := a.available_balance if a.available_balance is not None else a.booked_balance)
        is not None
    ]
    has_available = any(a.available_balance is not None for a in nok)
    return (
        sum(booked, ZERO).quantize(ORE) if booked else None,
        sum(usable, ZERO).quantize(ORE) if has_available else None,
    )


async def _live_psd2_context(
    db: AsyncSession, company: Company
) -> tuple[tuple[LiveBankAccountSnapshot, ...], int, Decimal]:
    """Read active PSD2 connected-account balances and non-final outgoing payments (DB-only)."""
    ref_now = as_utc(utc_now())
    consents = list(
        await db.scalars(
            select(BankConsent)
            .where(BankConsent.company_id == company.id)
            .order_by(BankConsent.created_at.desc(), BankConsent.id.desc())
        )
    )
    active_status_by_consent: dict[int, str] = {}
    for consent in consents:
        health = open_banking.evaluate_consent_health(consent, now=ref_now)
        if health.effective_status in _ACTIVE_CONSENT_STATUSES:
            active_status_by_consent[consent.id] = health.effective_status

    snapshots: list[LiveBankAccountSnapshot] = []
    if active_status_by_consent:
        connected_rows = list(
            await db.scalars(
                select(BankConnectedAccount)
                .where(
                    BankConnectedAccount.company_id == company.id,
                    BankConnectedAccount.consent_id.in_(tuple(active_status_by_consent)),
                )
                .options(selectinload(BankConnectedAccount.company_bank_account))
                .order_by(BankConnectedAccount.created_at.desc(), BankConnectedAccount.id.desc())
            )
        )
        for acct in connected_rows:
            ccy = (acct.balance_currency or acct.currency or "NOK").strip().upper()
            booked = (
                quantize_money(acct.booked_balance) if acct.booked_balance is not None else None
            )
            avail = (
                quantize_money(acct.available_balance)
                if acct.available_balance is not None
                else None
            )
            account_no = (
                acct.company_bank_account.account
                if acct.company_bank_account is not None
                else (acct.bban or acct.iban)
            )
            snapshots.append(
                LiveBankAccountSnapshot(
                    connected_account_id=acct.id,
                    name=acct.name,
                    account=account_no,
                    currency=ccy,
                    booked_balance=booked,
                    available_balance=avail,
                    balance_fetched_at=acct.balance_fetched_at,
                    last_synced_at=acct.last_synced_at,
                    consent_status=active_status_by_consent[acct.consent_id],
                    balance_date=(
                        as_utc(acct.balance_fetched_at).astimezone(OSLO).date()
                        if acct.balance_fetched_at is not None
                        else None
                    ),
                    bank_account_id=acct.company_bank_account_id,
                )
            )

    pending_rows = list(
        await db.scalars(
            select(BankPaymentInstruction).where(
                BankPaymentInstruction.company_id == company.id,
                BankPaymentInstruction.status.notin_(tuple(_FINAL_PSD2_PAYMENT_STATUSES)),
            )
        )
    )
    pending_count = len(pending_rows)
    pending_total = ZERO
    for instr in pending_rows:
        instr_ccy = (instr.currency or "NOK").strip().upper()
        if instr_ccy == "NOK":
            pending_total += quantize_money(instr.amount)
        elif (
            instr.cost_amount is not None
            and (instr.cost_currency or "NOK").strip().upper() == "NOK"
        ):
            pending_total += quantize_money(instr.cost_amount)

    return tuple(snapshots), pending_count, quantize_money(pending_total)

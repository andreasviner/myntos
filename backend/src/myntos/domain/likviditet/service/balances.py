"""Opening GL cash account balances and cached live PSD2 bank context."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc, utc_now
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


async def _live_psd2_context(
    db: AsyncSession, company: Company
) -> tuple[tuple[LiveBankAccountSnapshot, ...], Decimal | None, Decimal | None, int, Decimal]:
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
    booked_sum = ZERO
    has_booked = False
    avail_sum = ZERO
    has_avail = False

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
                )
            )
            if ccy == "NOK":
                if booked is not None:
                    booked_sum += booked
                    has_booked = True
                if avail is not None:
                    avail_sum += avail
                    has_avail = True

    live_booked_total = booked_sum.quantize(ORE) if has_booked else None
    live_available_total = avail_sum.quantize(ORE) if has_avail else None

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

    return (
        tuple(snapshots),
        live_booked_total,
        live_available_total,
        pending_count,
        quantize_money(pending_total),
    )

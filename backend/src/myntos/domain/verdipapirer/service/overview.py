"""Consolidated securities, broker-account (1960), transfer, and GL reconciliation view."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.ledger import kontoplan
from myntos.domain.ledger.chart import (
    BANK_FEE_ACCOUNT,
    CASH_ACCOUNT,
    VERDIPAPIR_JOURNAL_ID,
    VERDIPAPIR_TRANSFER_VOUCHER_TYPE,
)
from myntos.domain.ledger.company_submodels import BankAccountKind
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    CompanyBankAccount,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.verdipapirer.models import SecurityEventType

from ._common import (
    _CENT,
    KNOWN_SECURITY_ASSET_ACCOUNTS,
    ZERO,
    AccountTransferView,
    BrokerAccountBalanceView,
    FritaksmetodenSummary,
    SecuritiesOverviewView,
    SecurityGlReconciliationView,
)
from .crud import list_securities
from .tax import summarize_fritaksmetoden

_SECURITIES_GL_PREFIXES: tuple[str, ...] = (
    "131",
    "133",
    "135",
    "136",
    "180",
    "181",
    "183",
    "184",
    "188",
)


async def _gl_balances_up_to(
    db: AsyncSession, *, company: Company, cutoff: date
) -> dict[str, Decimal]:
    """Return cumulative posted GL balance (debit - credit) per account_number up to ``cutoff``."""
    rows = await db.execute(
        select(
            Account.account_number,
            func.coalesce(func.sum(TransactionLine.debit), 0),
            func.coalesce(func.sum(TransactionLine.credit), 0),
        )
        .select_from(TransactionLine)
        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .join(Account, Account.id == TransactionLine.account_id)
        .where(
            Journal.company_id == company.id,
            Account.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.transaction_date <= cutoff,
        )
        .group_by(Account.account_number)
    )
    return {
        str(num): (Decimal(str(deb)) - Decimal(str(cred))).quantize(_CENT)
        for num, deb, cred in rows.all()
    }


async def _recent_transfers(
    db: AsyncSession, *, company: Company, year: int, limit: int = 30
) -> list[AccountTransferView]:
    """Return recent VERD kontooverforing vouchers for ``company`` (newest first)."""
    txs = list(
        await db.scalars(
            select(Transaction)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Journal.journal_id == VERDIPAPIR_JOURNAL_ID,
                Transaction.voucher_type == VERDIPAPIR_TRANSFER_VOUCHER_TYPE,
                Transaction.posted_at.is_not(None),
                Transaction.reverses_transaction_pk.is_(None),
                Transaction.financial_year == year,
            )
            .options(selectinload(Transaction.lines).selectinload(TransactionLine.account))
            .order_by(Transaction.transaction_date.desc(), Transaction.id.desc())
            .limit(limit)
        )
    )
    if not txs:
        return []
    orig_ids = [t.id for t in txs]
    rev_rows = await db.execute(
        select(Transaction.reverses_transaction_pk, Transaction.transaction_id)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.reverses_transaction_pk.in_(orig_ids),
        )
    )
    rev_by_orig = {int(orig_id): str(vno) for orig_id, vno in rev_rows.all() if orig_id is not None}

    views: list[AccountTransferView] = []
    for tx in txs:
        from_line = next((ln for ln in tx.lines if ln.credit > ZERO), None)
        fee_line = next(
            (
                ln
                for ln in tx.lines
                if ln.debit > ZERO and ln.account.account_number == BANK_FEE_ACCOUNT
            ),
            None,
        )
        to_line = next(
            (
                ln
                for ln in tx.lines
                if ln.debit > ZERO and ln.account.account_number != BANK_FEE_ACCOUNT
            ),
            None,
        )
        if from_line is None or to_line is None:
            continue
        rev_no = rev_by_orig.get(tx.id)
        views.append(
            AccountTransferView(
                voucher_id=tx.id,
                voucher_no=tx.transaction_id,
                occurred_on=tx.transaction_date,
                from_account=from_line.account.account_number,
                from_account_description=from_line.account.description,
                to_account=to_line.account.account_number,
                to_account_description=to_line.account.description,
                amount=to_line.debit.quantize(_CENT),
                fee_amount=fee_line.debit.quantize(_CENT) if fee_line is not None else ZERO,
                description=tx.description,
                reversed=rev_no is not None,
                reversal_voucher_no=rev_no,
                created_at=tx.posted_at or tx.system_entry_date,
            )
        )
    return views


async def get_securities_overview(
    db: AsyncSession, *, company: Company, year: int
) -> SecuritiesOverviewView:
    """Build the complete broker-account, GL reconciliation, and fritaksmetoden overview."""
    cutoff = date(year, 12, 31)
    balances = await _gl_balances_up_to(db, company=company, cutoff=cutoff)
    securities = await list_securities(db, company=company)

    accounts = list(
        await db.scalars(
            select(Account).where(Account.company_id == company.id).order_by(Account.account_number)
        )
    )
    accounts_by_no = {acc.account_number: acc for acc in accounts}

    bank_accounts = list(
        await db.scalars(
            select(CompanyBankAccount)
            .where(CompanyBankAccount.company_id == company.id)
            .order_by(CompanyBankAccount.is_primary.desc(), CompanyBankAccount.id.asc())
        )
    )

    broker_views: list[BrokerAccountBalanceView] = []
    seen_gl_numbers: set[str] = set()
    for ba in bank_accounts:
        gl_no = ba.effective_ledger_account
        gl_acc = accounts_by_no.get(gl_no)
        kind = getattr(ba, "account_kind", BankAccountKind.NORSK_BANK.value) or "norsk_bank"
        seen_gl_numbers.add(gl_no)
        broker_views.append(
            BrokerAccountBalanceView(
                bank_account_id=ba.id,
                account_kind=kind,
                account=ba.account,
                label=ba.label or (gl_acc.description if gl_acc is not None else ba.account),
                currency=ba.currency or "NOK",
                ledger_account_number=gl_no,
                ledger_account_description=gl_acc.description if gl_acc is not None else gl_no,
                gl_balance=balances.get(gl_no, ZERO),
            )
        )

    # Also surface any active bank/broker GL accounts (1920, 1960+, or is_bank_account)
    # that do not yet have a CompanyBankAccount row so users never miss an account.
    for acc in accounts:
        if not acc.is_active:
            continue
        if acc.account_number in seen_gl_numbers:
            continue
        if acc.account_number == CASH_ACCOUNT:
            continue
        if kontoplan.counts_as_bank(acc) or acc.account_number.startswith("196"):
            inferred_kind = (
                BankAccountKind.AKSJEMEGLER.value
                if acc.account_number.startswith("196")
                else BankAccountKind.NORSK_BANK.value
            )
            broker_views.append(
                BrokerAccountBalanceView(
                    bank_account_id=None,
                    account_kind=inferred_kind,
                    account=None,
                    label=acc.description,
                    currency="NOK",
                    ledger_account_number=acc.account_number,
                    ledger_account_description=acc.description,
                    gl_balance=balances.get(acc.account_number, ZERO),
                )
            )
            seen_gl_numbers.add(acc.account_number)

    # Sort broker/1960 accounts first, then standard 1920 bank accounts.
    broker_views.sort(
        key=lambda item: (
            0 if item.account_kind != BankAccountKind.NORSK_BANK.value else 1,
            item.ledger_account_number,
            item.bank_account_id or 0,
        )
    )

    # Reconcile register book values as of ``cutoff`` against posted GL balances
    # per securities account by unwinding any unreversed events dated after cutoff.
    register_by_account: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for sec in securities:
        active_txs = [
            tx
            for tx in sec.transactions
            if tx.transaction_pk is not None and tx.reversal_transaction_pk is None
        ]
        balance_txs = [tx for tx in active_txs if tx.event_type != SecurityEventType.UTBYTTE.value]
        if balance_txs:
            has_tx_by_cutoff = any(tx.event_date <= cutoff for tx in balance_txs)
            if not has_tx_by_cutoff and sec.acquired_on is not None and sec.acquired_on > cutoff:
                as_of_book_value = ZERO
            else:
                post_cutoff_delta = sum(
                    (
                        (tx.cost_basis_delta or ZERO) + (tx.book_value_adjustment_delta or ZERO)
                        for tx in balance_txs
                        if tx.event_date > cutoff
                    ),
                    ZERO,
                )
                as_of_book_value = (sec.book_value - post_cutoff_delta).quantize(_CENT)
        # Legacy security (or dividend-only security) with no balance-changing VERD
        # events: include only if acquired by cutoff.
        elif sec.acquired_on is not None and sec.acquired_on > cutoff:
            as_of_book_value = ZERO
        else:
            as_of_book_value = sec.book_value
        register_by_account[sec.account_code] = (
            register_by_account[sec.account_code] + as_of_book_value
        ).quantize(_CENT)

    recon_numbers: set[str] = set(register_by_account.keys())
    for acc in accounts:
        if acc.account_type is not AccountType.EIENDEL:
            continue
        if (
            acc.account_number in KNOWN_SECURITY_ASSET_ACCOUNTS
            or acc.account_number.startswith(_SECURITIES_GL_PREFIXES)
        ) and balances.get(acc.account_number, ZERO) != ZERO:
            recon_numbers.add(acc.account_number)

    reconciliation: list[SecurityGlReconciliationView] = []
    for acc_no in sorted(recon_numbers):
        reg_val = register_by_account.get(acc_no, ZERO).quantize(_CENT)
        gl_val = balances.get(acc_no, ZERO).quantize(_CENT)
        diff = (gl_val - reg_val).quantize(_CENT)
        gl_acc = accounts_by_no.get(acc_no)
        reconciliation.append(
            SecurityGlReconciliationView(
                account_number=acc_no,
                description=gl_acc.description if gl_acc is not None else acc_no,
                register_book_value=reg_val,
                gl_balance=gl_val,
                difference=diff,
                status="avstemt" if diff == ZERO else "avvik",
            )
        )

    transfers = await _recent_transfers(db, company=company, year=year)
    is_enk = (company.organisation_form or "").strip().upper() == "ENK"
    fritak = FritaksmetodenSummary() if is_enk else summarize_fritaksmetoden(securities, year=year)

    return SecuritiesOverviewView(
        company_id=company.id,
        year=year,
        as_of=cutoff,
        broker_accounts=broker_views,
        gl_reconciliation=reconciliation,
        year_fritaksmetoden=fritak,
        recent_transfers=transfers,
    )

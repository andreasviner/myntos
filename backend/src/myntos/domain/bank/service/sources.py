"""What Myntos already holds from the bank for each of a company's bank accounts.

Reconciliation, liquidity, the client overview and the KI plugin all ask the same
question before they use bank figures: is this account connected, is there only an
uploaded statement, or is there nothing? It is answered here, per account and from
the database alone, so nobody else has to know which kinds of connection exist.

- An account is ``tilkoblet`` through a granted, unexpired PSD2 consent with a stored
  balance, or through an active direct connection to a bank that has delivered a
  statement for that account. Which direct banks exist comes from the connector registry.
- A balance is only given together with the day it is true for. When either is unknown,
  both are left out.
- The stored balance of an expired or withdrawn consent is never used. What was imported
  while a connection was alive is still a statement, and counts as ``fil``.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager

from myntos.core.clock import OSLO, as_utc
from myntos.domain.bank import camt
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.bank.payment_models import BankConnectedAccount, BankConsent
from myntos.domain.ledger.models import Company, CompanyBankAccount

from ._common import _ORE
from .suggestions import _ACTIVE_CONSENT_STATUSES

if TYPE_CHECKING:
    from myntos.domain.koblinger.adapters.bank import BankConnectorAdapter

# Kept for downstream compatibility; internal filtering always uses
# ``open_banking.psd2_statement_formats()`` so every registered PSD2 provider is covered.
PSD2_STATEMENT_FORMAT = "ztl-v2"


class BankDataLevel(StrEnum):
    """How Myntos gets figures from the bank for one account."""

    TILKOBLET = "tilkoblet"
    FIL = "fil"
    INGEN = "ingen"


@dataclass(frozen=True)
class BankAccountSource:
    """What is stored from the bank for one of the company's bank accounts."""

    bank_account_id: int
    ledger_account_number: str
    level: BankDataLevel
    #: Booked balance in NOK, only when it is really known.
    balance: Decimal | None
    #: The day ``balance`` is true for.
    balance_date: date | None
    #: The bank or the connection, as a person knows it.
    source_name: str | None
    #: The newest day with bank lines.
    lines_through: date | None


@dataclass(frozen=True)
class DirectBankConnection:
    """An active direct connection that delivers statements for a bank account."""

    connection_id: int
    name: str
    last_synced_at: datetime | None


def _oslo_date(moment: datetime) -> date:
    return as_utc(moment).astimezone(OSLO).date()


def closing_balance_holds(
    *, statement_format: str, verified: bool, imported_at: datetime, to_date: date
) -> bool:
    """Whether a stored statement's closing balance is what the bank had on its last day.

    Ask this before using a closing balance from the database. PSD2 gives the balance of
    the moment it is asked, and syncs of an earlier period used to store that figure on
    the period's last day, where it does not belong.
    """
    from myntos.integrations import open_banking

    if open_banking.is_psd2_statement_format(statement_format) and (
        _oslo_date(imported_at) != to_date
    ):
        return False
    return verified


def has_known_balance(statement: BankStatement) -> bool:
    """:func:`closing_balance_holds` for a statement loaded together with its ``file``."""
    return closing_balance_holds(
        statement_format=statement.file.camt_version,
        verified=statement.has_verified_balance,
        imported_at=statement.imported_at,
        to_date=statement.to_date,
    )


def _direct_banks() -> dict[str, BankConnectorAdapter]:
    # Imported here because the connector package imports this one for its bank sync.
    from myntos.domain.koblinger.adapters import list_adapters
    from myntos.domain.koblinger.adapters.bank import BankConnectorAdapter

    return {
        adapter.manifest.slug: adapter
        for adapter in list_adapters()
        if isinstance(adapter, BankConnectorAdapter)
    }


async def direct_connections_by_account(
    db: AsyncSession, company_ids: Collection[int]
) -> dict[int, dict[int, DirectBankConnection]]:
    """Per company, the bank accounts an active direct bank connection delivers for.

    A connection has no list of accounts of its own: it covers those it has made
    statements for since it was set up. A connection that is paused, failing or
    waiting for sign-in covers none.
    """
    from myntos.domain.koblinger.models import CommerceConnection

    banks = _direct_banks()
    if not company_ids or not banks:
        return {}
    connections = (
        await db.execute(
            select(
                CommerceConnection.id,
                CommerceConnection.company_id,
                CommerceConnection.provider,
                CommerceConnection.config_json,
                CommerceConnection.created_at,
                CommerceConnection.last_synced_at,
            )
            .where(
                CommerceConnection.company_id.in_(company_ids),
                CommerceConnection.provider.in_(banks),
                CommerceConnection.status == "active",
            )
            .order_by(CommerceConnection.id)
        )
    ).all()
    if not connections:
        return {}
    delivered = (
        await db.execute(
            select(
                BankStatement.company_id,
                BankStatement.bank_account_id,
                BankStatementFile.camt_version,
                BankStatementFile.message_id,
                func.max(BankStatement.imported_at),
                func.max(BankStatement.to_date),
            )
            .join(BankStatementFile, BankStatementFile.id == BankStatement.file_id)
            .where(
                BankStatement.company_id.in_({row.company_id for row in connections}),
                BankStatementFile.camt_version.in_(
                    {banks[row.provider].statement_format for row in connections}
                ),
            )
            .group_by(
                BankStatement.company_id,
                BankStatement.bank_account_id,
                BankStatementFile.camt_version,
                BankStatementFile.message_id,
            )
        )
    ).all()

    covered: dict[int, dict[int, DirectBankConnection]] = {}
    for connection in connections:
        adapter = banks[connection.provider]
        limited_to = adapter.selected_account_number(connection.config_json or {})
        reference = adapter.statement_reference(limited_to) if limited_to else None
        connected_at = as_utc(connection.created_at)
        for company_id, account_id, label, message_id, imported_at, to_date in delivered:
            if company_id != connection.company_id or label != adapter.statement_format:
                continue
            if reference is not None and message_id != reference:
                continue
            # Connecting again the same day finds the statement that is already stored.
            if as_utc(imported_at) < connected_at and to_date < _oslo_date(connected_at):
                continue
            covered.setdefault(company_id, {}).setdefault(
                account_id,
                DirectBankConnection(
                    connection_id=connection.id,
                    name=adapter.manifest.name,
                    last_synced_at=connection.last_synced_at,
                ),
            )
    return covered


async def direct_bank_names_by_company(
    db: AsyncSession, company_ids: Collection[int]
) -> dict[int, tuple[str, ...]]:
    """The banks each company has an active direct connection to, by the name people know."""
    from myntos.domain.koblinger.models import CommerceConnection

    banks = _direct_banks()
    if not company_ids or not banks:
        return {}
    rows = await db.execute(
        select(CommerceConnection.company_id, CommerceConnection.provider)
        .where(
            CommerceConnection.company_id.in_(company_ids),
            CommerceConnection.provider.in_(banks),
            CommerceConnection.status == "active",
        )
        .distinct()
    )
    found: dict[int, set[str]] = {}
    for company_id, provider in rows:
        found.setdefault(company_id, set()).add(banks[provider].manifest.name)
    return {company_id: tuple(sorted(names)) for company_id, names in found.items()}


async def _consented_accounts(
    db: AsyncSession, *, company: Company
) -> dict[int, BankConnectedAccount]:
    """The company's bank accounts with a stored balance under a PSD2 consent that still runs."""
    from myntos.integrations import open_banking

    rows = await db.scalars(
        select(BankConnectedAccount)
        .join(BankConnectedAccount.consent)
        .where(
            BankConnectedAccount.company_id == company.id,
            BankConsent.company_id == company.id,
            BankConsent.status.in_(_ACTIVE_CONSENT_STATUSES),
            BankConnectedAccount.company_bank_account_id.is_not(None),
            BankConnectedAccount.booked_balance.is_not(None),
        )
        .options(contains_eager(BankConnectedAccount.consent))
        # A renewed consent has its own row for the same account; the newest goes last and wins.
        .order_by(BankConnectedAccount.id)
    )
    return {
        row.company_bank_account_id: row
        for row in rows
        if row.company_bank_account_id is not None
        and open_banking.evaluate_consent_health(row.consent).effective_status
        in _ACTIVE_CONSENT_STATUSES
    }


def _stored_balance(account: BankConnectedAccount) -> tuple[Decimal, date] | None:
    """The balance the bank gave over PSD2 and the day it was fetched, when it is in NOK."""
    currency = (account.balance_currency or account.currency or camt.NOK).upper()
    if account.booked_balance is None or account.balance_fetched_at is None or currency != camt.NOK:
        return None
    return account.booked_balance.quantize(_ORE), _oslo_date(account.balance_fetched_at)


@dataclass(frozen=True)
class _StatementFigures:
    balances: dict[int, tuple[Decimal, date]]
    lines_through: dict[int, date]
    #: The format of the newest statement per account, which tells where it came from.
    newest_format: dict[int, str]


async def _statement_figures(
    db: AsyncSession, *, company: Company, include_psd2: bool
) -> _StatementFigures:
    statements = (
        select(
            BankStatement.bank_account_id,
            BankStatement.to_date,
            BankStatement.closing_balance,
            BankStatement.has_verified_balance,
            BankStatement.imported_at,
            BankStatementFile.camt_version,
        )
        .join(BankStatementFile, BankStatementFile.id == BankStatement.file_id)
        .where(BankStatement.company_id == company.id)
        .order_by(BankStatement.to_date.desc(), BankStatement.id.desc())
    )
    lines = (
        select(BankStatementLine.bank_account_id, func.max(BankStatementLine.booking_date))
        .where(BankStatementLine.company_id == company.id)
        .group_by(BankStatementLine.bank_account_id)
    )
    if not include_psd2:
        from myntos.integrations import open_banking

        psd2_formats = open_banking.psd2_statement_formats()
        statements = statements.where(BankStatementFile.camt_version.notin_(psd2_formats))
        lines = (
            lines.join(BankStatement, BankStatement.id == BankStatementLine.statement_id)
            .join(BankStatementFile, BankStatementFile.id == BankStatement.file_id)
            .where(BankStatementFile.camt_version.notin_(psd2_formats))
        )

    balances: dict[int, tuple[Decimal, date]] = {}
    newest_format: dict[int, str] = {}
    for account_id, to_date, closing, verified, imported_at, label in await db.execute(statements):
        newest_format.setdefault(account_id, label)
        if closing_balance_holds(
            statement_format=label, verified=verified, imported_at=imported_at, to_date=to_date
        ):
            balances.setdefault(account_id, (closing.quantize(_ORE), to_date))
    lines_through = {row[0]: row[1] for row in await db.execute(lines)}
    return _StatementFigures(balances, lines_through, newest_format)


async def bank_account_sources(
    db: AsyncSession, *, company: Company, include_psd2: bool = True
) -> tuple[BankAccountSource, ...]:
    """What is stored from the bank for each of the company's accounts, the main one first.

    ``include_psd2=False`` leaves out everything that came over PSD2, for a key or a plan
    that may not see it. Nothing is ever fetched from a bank here.
    """
    accounts = list(
        await db.scalars(
            select(CompanyBankAccount)
            .where(CompanyBankAccount.company_id == company.id)
            .order_by(CompanyBankAccount.is_primary.desc(), CompanyBankAccount.id)
        )
    )
    if not accounts:
        return ()
    consented = await _consented_accounts(db, company=company) if include_psd2 else {}
    direct = (await direct_connections_by_account(db, [company.id])).get(company.id, {})
    stored = await _statement_figures(db, company=company, include_psd2=include_psd2)
    names = {bank.statement_format: bank.manifest.name for bank in _direct_banks().values()}

    sources: list[BankAccountSource] = []
    for account in accounts:
        psd2 = consented.get(account.id)
        connection = direct.get(account.id)
        known = [stored.balances[account.id]] if account.id in stored.balances else []
        if psd2 is not None and (live := _stored_balance(psd2)) is not None:
            known.insert(0, live)
        # The newest day wins, and on the same day what the connection says.
        balance, balance_date = max(known, key=lambda item: item[1], default=(None, None))
        lines_through = stored.lines_through.get(account.id)

        source_name: str | None = None
        if psd2 is not None:
            level = BankDataLevel.TILKOBLET
            source_name = psd2.consent.bank_name or psd2.name
        elif connection is not None:
            level = BankDataLevel.TILKOBLET
            source_name = connection.name
        elif balance is not None or lines_through is not None:
            level = BankDataLevel.FIL
            source_name = names.get(stored.newest_format.get(account.id, ""))
        else:
            level = BankDataLevel.INGEN
        sources.append(
            BankAccountSource(
                bank_account_id=account.id,
                ledger_account_number=account.effective_ledger_account,
                level=level,
                balance=balance,
                balance_date=balance_date,
                source_name=source_name,
                lines_through=lines_through,
            )
        )
    return tuple(sources)

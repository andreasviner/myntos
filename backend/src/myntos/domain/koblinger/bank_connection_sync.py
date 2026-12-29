"""Stores what a direct bank connection delivers as statements and lines on ``/bank/``.

The same for every bank: anything special to one bank lives in its
:class:`~myntos.domain.koblinger.adapters.bank.BankConnectorAdapter`, and every name,
label and file name here comes from that adapter.

- **Company isolation:** every bank account, file, statement and line that is read or
  written belongs to ``company``.
- **No duplicates:** the bank's own id for a movement is stored in
  ``BankStatementLine.bank_reference``, and ``bank_service.plan_bank_lines`` recognises
  both earlier syncs and lines already imported from a file or over PSD2.
- **No invented balance:** a statement's balance is only marked as verified when the bank
  gave it for the statement's last day. An amount from another day is never moved there.
- **No guessing:** an account that cannot be tied to one of the company's is skipped with
  a warning, not put on the wrong ledger account.
- The bank and Norges Bank are only called between database transactions.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import oslo_today, utc_now
from myntos.db.session import release_db_before_io, run_uninterruptible
from myntos.domain.bank import camt
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.errors import (
    BankStatementConflictError,
    UnsupportedStatementCurrencyError,
)
from myntos.domain.bank.models import (
    MAX_BANK_REFERENCE_LENGTH,
    BankStatement,
    BankStatementFile,
    BankStatementLine,
)
from myntos.domain.bank.service import _cut
from myntos.domain.bilag import service as bilag_service
from myntos.domain.koblinger._sync_persistence import (
    lock_connection_for_sync_write,
    mirror_connection_sync_state,
    parse_sync_cursor_date,
)
from myntos.domain.koblinger._sync_result import SyncResult
from myntos.domain.koblinger.adapters.bank import (
    BankConnectorAdapter,
    BankFeedAccount,
    BankFeedBalance,
    BankFeedBatch,
    BankFeedTransaction,
    normalize_account_number,
)
from myntos.domain.koblinger.canonical import MAX_COMMERCE_MONEY
from myntos.domain.koblinger.errors import ConnectorSyncError, InvalidConnectorConfigError
from myntos.domain.koblinger.models import CommerceConnection
from myntos.domain.ledger.bankkonto import format_bank_account
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import BANK_ACCOUNT
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.integrations import norgesbank
from myntos.storage import get_storage
from myntos.storage.base import DocumentStorage

logger = logging.getLogger(__name__)

BANK_SNAPSHOT_CONTENT_TYPE = "application/json"


@dataclass(frozen=True)
class BankAccountFetch:
    """What the bank answered for one account."""

    account: BankFeedAccount
    batch: BankFeedBatch
    balance: BankFeedBalance | None


async def fetch_bank_accounts(
    adapter: BankConnectorAdapter,
    *,
    credentials: dict[str, Any],
    config: dict[str, Any],
    since: date,
    until: date,
    http_client: httpx.AsyncClient,
) -> list[BankAccountFetch]:
    """Ask the bank for movements and balance on every account the connection covers."""
    accounts = await adapter.fetch_accounts(credentials=credentials, http_client=http_client)
    fetched: list[BankAccountFetch] = []
    for account in adapter.select_accounts(accounts, config=config):
        batch = await adapter.fetch_account_transactions(
            credentials=credentials,
            account=account,
            start_date=since,
            end_date=until,
            http_client=http_client,
        )
        balance: BankFeedBalance | None = None
        try:
            balance = await adapter.fetch_account_balance(
                credentials=credentials,
                account=account,
                as_of_date=until,
                http_client=http_client,
            )
        except ConnectorSyncError:
            # The movements are still worth storing; the statement just has no balance.
            logger.warning("No balance from %s during bank sync", adapter.manifest.slug)
        fetched.append(BankAccountFetch(account=account, batch=batch, balance=balance))
    return fetched


def _feed_tx_to_parsed_entry(tx: BankFeedTransaction) -> camt.ParsedEntry:
    """Convert one booked :class:`BankFeedTransaction` into a :class:`camt.ParsedEntry`."""
    remittance = tx.message or next((part for part in tx.details if part), None)

    extra_parts: list[str] = []
    seen_lower: set[str] = {remittance.casefold()} if remittance else set()
    for candidate in tx.details:
        if candidate and candidate.casefold() not in seen_lower:
            seen_lower.add(candidate.casefold())
            extra_parts.append(candidate)
    if (
        tx.original_currency
        and tx.original_amount is not None
        and tx.original_currency != tx.currency
    ):
        extra_parts.append(f"({tx.original_currency} {tx.original_amount:.2f})")

    additional_info = " | ".join(extra_parts)[:500] if extra_parts else None
    is_fx = tx.currency != camt.NOK
    return camt.ParsedEntry(
        booking_date=tx.booking_date,
        value_date=tx.value_date,
        amount=tx.amount,
        direction=tx.direction,
        currency=tx.currency,
        counterparty_name=tx.counterparty_name,
        remittance=remittance,
        kid=tx.kid,
        end_to_end_id=tx.end_to_end_id,
        bank_reference=tx.id,
        additional_info=additional_info,
        reversal=False,
        original_currency=tx.currency if is_fx else None,
        original_amount=tx.amount if is_fx else None,
    )


def _match_bank_accounts(
    fetched: list[BankAccountFetch],
    company_bank_accounts: list[CompanyBankAccount],
    *,
    bank_name: str,
    configured_gl: str,
) -> tuple[list[tuple[BankAccountFetch, CompanyBankAccount]], list[str]]:
    """Pair the bank's accounts with the company's, and say which ones could not be placed."""
    by_number: dict[str, CompanyBankAccount] = {}
    for ba in company_bank_accounts:
        norm = normalize_account_number(ba.account)
        if norm:
            by_number[norm] = ba

    matched: list[tuple[BankAccountFetch, CompanyBankAccount]] = []
    claimed_ba_ids: set[int] = set()
    unmatched: list[BankAccountFetch] = []

    for item in fetched:
        direct = by_number.get(item.account.account_number)
        if direct is not None and direct.id not in claimed_ba_ids:
            matched.append((item, direct))
            claimed_ba_ids.add(direct.id)
        else:
            unmatched.append(item)

    warnings: list[str] = []
    if not unmatched:
        return matched, warnings

    unclaimed_bas = [ba for ba in company_bank_accounts if ba.id not in claimed_ba_ids]
    if len(unmatched) == 1:
        item = unmatched[0]
        formatted_num = format_bank_account(item.account.account_number)
        gl_candidates = [ba for ba in unclaimed_bas if ba.effective_ledger_account == configured_gl]
        if len(gl_candidates) == 1:
            matched.append((item, gl_candidates[0]))
            return matched, warnings
        if len(gl_candidates) > 1:
            warnings.append(
                f"{bank_name}-konto {formatted_num} ble hoppet over fordi flere bankkontoer i "
                f"Myntos deler hovedbokskonto {configured_gl}. Registrer kontonummeret under "
                "Selskapet for entydig kobling."
            )
            return matched, warnings
        if (
            len(company_bank_accounts) == 1
            and len(unclaimed_bas) == 1
            and configured_gl == BANK_ACCOUNT
        ):
            matched.append((item, unclaimed_bas[0]))
            return matched, warnings
        warnings.append(
            f"{bank_name}-konto {formatted_num} ble hoppet over fordi den ikke er registrert på "
            f"selskapet og ingen entydig bankkonto på hovedbokskonto {configured_gl} ble funnet."
        )
        return matched, warnings

    for item in unmatched:
        formatted_num = format_bank_account(item.account.account_number)
        warnings.append(
            f"{bank_name}-konto {formatted_num} ble hoppet over fordi den ikke er registrert på "
            "selskapet. Legg til kontonummeret under Selskapet eller velg et kontonummer i "
            "tilkoblingen."
        )
    return matched, warnings


async def _entries_in_nok(entries: list[camt.ParsedEntry]) -> list[camt.ParsedEntry]:
    """Convert movements in other currencies at Norges Bank's rate for the day they were booked."""
    rates: dict[tuple[str, date], Decimal] = {}
    converted: list[camt.ParsedEntry] = []
    for entry in entries:
        if entry.currency == camt.NOK:
            converted.append(entry)
            continue
        key = (entry.currency, entry.booking_date)
        if key not in rates:
            try:
                quoted = await norgesbank.rate_for(entry.currency, on=entry.booking_date)
            except norgesbank.RateUnavailableError as error:
                raise UnsupportedStatementCurrencyError(
                    f"Fant ikke valutakurs fra Norges Bank for {entry.currency} per "
                    f"{entry.booking_date.isoformat()}."
                ) from error
            rates[key] = quoted.kroner_per_unit
        converted.append(camt.convert_entry_to_nok(entry, exchange_rate=rates[key]))
    return converted


def _balance_on(
    fetched: BankAccountFetch, *, day: date, today: date | None = None
) -> Decimal | None:
    """The booked balance in NOK on ``day``, or ``None`` when the bank did not give just that."""
    effective_today = today if today is not None else oslo_today()
    if fetched.account.currency != camt.NOK or day > effective_today:
        return None
    balance = fetched.balance
    if balance is not None and balance.closing is not None and balance.as_of_date == day:
        return balance.closing
    # The account list carries the balance of this moment, which is only today's.
    if day == effective_today and fetched.batch.skipped_unbooked == 0:
        return fetched.account.current_balance
    return None


def _snapshot(
    fetched: BankAccountFetch,
    *,
    adapter: BankConnectorAdapter,
    company_account_number: str,
    since: date,
    until: date,
) -> bytes:
    """The bank's answer as stable JSON, so the same answer is recognised as the same file."""
    account, balance = fetched.account, fetched.balance
    booked = sorted(fetched.batch.booked, key=lambda tx: (tx.booking_date, tx.id or ""))
    payload: dict[str, Any] = {
        "provider": adapter.manifest.slug,
        "api_version": adapter.api_version,
        "account_number": company_account_number,
        "external_account_number": account.account_number,
        "external_account_name": account.name,
        "external_account_type": account.account_type,
        "from_date": since.isoformat(),
        "to_date": until.isoformat(),
        "balance": (
            {
                "as_of_date": balance.as_of_date.isoformat(),
                "opening": f"{balance.opening:.2f}" if balance.opening is not None else None,
                "closing": f"{balance.closing:.2f}" if balance.closing is not None else None,
            }
            if balance is not None
            else None
        ),
        "booked_transactions": [tx.raw for tx in booked],
    }
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")


@dataclass(frozen=True)
class _StoredAccount:
    statement_id: int | None
    lines_new: int
    lines_known: int


@dataclass(frozen=True)
class _PreparedSnapshot:
    digest: str
    filename: str
    byte_size: int
    storage_key: str | None


async def _prepare_bank_snapshot(
    db: AsyncSession,
    fetched: BankAccountFetch,
    *,
    company: Company,
    bank_account: CompanyBankAccount,
    entries: list[camt.ParsedEntry],
    adapter: BankConnectorAdapter,
    since: date,
    until: date,
    today: date | None = None,
    storage: DocumentStorage,
) -> _PreparedSnapshot:
    """Upload a direct-bank snapshot before ``plan_bank_lines(mutate_existing=True)`` locks rows."""
    snapshot = _snapshot(
        fetched,
        adapter=adapter,
        company_account_number=bank_account.account,
        since=since,
        until=until,
    )
    digest = hashlib.sha256(snapshot).hexdigest()
    slug = adapter.manifest.slug
    filename = f"{slug}-sync-{bank_account.account}-{since.isoformat()}-{until.isoformat()}.json"
    existing_id = await db.scalar(
        select(BankStatementFile.id).where(
            BankStatementFile.company_id == company.id, BankStatementFile.sha256 == digest
        )
    )
    if existing_id is not None:
        return _PreparedSnapshot(digest, filename, len(snapshot), None)

    closing = _balance_on(fetched, day=until, today=today)
    if closing is None:
        preview = await bank_service.plan_bank_lines(
            db,
            company_id=company.id,
            bank_account_id=bank_account.id,
            entries=entries,
            source="direct-api",
            skip_semantic_matches=True,
            mutate_existing=False,
            heal_duplicates=False,
            sync_from_date=since,
            sync_to_date=until,
        )
        if all(row.known for row in preview.rows):
            return _PreparedSnapshot(digest, filename, len(snapshot), None)

    await release_db_before_io(db)
    blob_key = await storage.save(
        content=snapshot, filename=filename, content_type=BANK_SNAPSHOT_CONTENT_TYPE
    )
    return _PreparedSnapshot(digest, filename, len(snapshot), blob_key)


async def _store_account(
    db: AsyncSession,
    fetched: BankAccountFetch,
    *,
    company: Company,
    bank_account: CompanyBankAccount,
    entries: list[camt.ParsedEntry],
    adapter: BankConnectorAdapter,
    since: date,
    until: date,
    today: date | None = None,
    prepared: _PreparedSnapshot,
    storage: DocumentStorage,
    user_id: int | None,
) -> _StoredAccount:
    """Archive the bank's answer and add the movements Myntos did not have (DB-only)."""
    plan = await bank_service.plan_bank_lines(
        db,
        company_id=company.id,
        bank_account_id=bank_account.id,
        entries=entries,
        source="direct-api",
        skip_semantic_matches=True,
        mutate_existing=True,
        heal_duplicates=False,
        sync_from_date=since,
        sync_to_date=until,
    )
    lines_known = sum(1 for row in plan.rows if row.known)
    lines_new = len(plan.rows) - lines_known
    closing = _balance_on(fetched, day=until, today=today)

    archived = await db.scalar(
        select(BankStatementFile)
        .where(
            BankStatementFile.company_id == company.id,
            BankStatementFile.sha256 == prepared.digest,
        )
        .options(selectinload(BankStatementFile.statements))
    )

    def _defer_unused_blob(blob_key: str | None) -> None:
        if blob_key is None:
            return
        from myntos.domain.identity import pitr_ledger

        async def _delete_unused() -> None:
            try:
                await storage.delete(blob_key)
            except Exception:
                logger.warning("Could not clean up bank sync blob %s", blob_key, exc_info=True)

        pitr_ledger.schedule_post_commit(db, _delete_unused)

    if archived is not None and lines_new == 0:
        _defer_unused_blob(prepared.storage_key)
        earlier = archived.statements[0].id if archived.statements else None
        return _StoredAccount(earlier, 0, lines_known)
    if lines_new == 0 and closing is None:
        _defer_unused_blob(prepared.storage_key)
        return _StoredAccount(None, 0, lines_known)

    slug = adapter.manifest.slug
    if archived is None:
        if prepared.storage_key is None:
            raise BankStatementConflictError(
                "En annen synkronisering av samme konto ble lagret samtidig. Prøv igjen."
            )
        archived = BankStatementFile(
            company_id=company.id,
            filename=prepared.filename,
            content_type=BANK_SNAPSHOT_CONTENT_TYPE,
            byte_size=prepared.byte_size,
            sha256=prepared.digest,
            storage_key=prepared.storage_key,
            camt_version=adapter.statement_format,
            message_id=adapter.statement_reference(fetched.account.account_number),
            uploaded_by_user_id=user_id,
        )
        db.add(archived)
    else:
        _defer_unused_blob(prepared.storage_key)
    net_change = sum(
        (e.amount if e.direction is CashFlowDirection.INN else -e.amount for e in entries), ZERO
    )
    opening_balance = (closing - net_change).quantize(ORE) if closing is not None else ZERO
    closing_balance = closing.quantize(ORE) if closing is not None else ZERO
    if (
        not opening_balance.is_finite()
        or abs(opening_balance) > MAX_COMMERCE_MONEY
        or not closing_balance.is_finite()
        or abs(closing_balance) > MAX_COMMERCE_MONEY
    ):
        raise ConnectorSyncError("saldoen fra banken er utenfor tillatt område")
    try:
        await db.flush()
        statement = BankStatement(
            company_id=company.id,
            file_id=archived.id,
            bank_account_id=bank_account.id,
            statement_ref=f"{slug.upper()}-{since.isoformat()}-{until.isoformat()}",
            from_date=since,
            to_date=until,
            opening_balance=opening_balance,
            closing_balance=closing_balance,
            has_verified_balance=closing is not None,
            lines_new=lines_new,
            lines_known=lines_known,
        )
        db.add(statement)
        await db.flush()
        for row in plan.rows:
            if row.known:
                continue
            entry = row.entry
            db.add(
                BankStatementLine(
                    company_id=company.id,
                    statement_id=statement.id,
                    bank_account_id=bank_account.id,
                    dedup_key=row.dedup_key,
                    booking_date=entry.booking_date,
                    value_date=entry.value_date,
                    amount=entry.amount,
                    direction=entry.direction,
                    currency=entry.original_currency or entry.currency,
                    counterparty_name=_cut(entry.counterparty_name, 255),
                    remittance=_cut(entry.remittance, 1000),
                    kid=_cut(entry.kid, 64),
                    end_to_end_id=_cut(entry.end_to_end_id, 64),
                    bank_reference=_cut(entry.bank_reference, MAX_BANK_REFERENCE_LENGTH),
                    additional_info=_cut(entry.additional_info, 500),
                )
            )
        await db.flush()
    except IntegrityError as error:
        raise BankStatementConflictError(
            "En annen synkronisering av samme konto ble lagret samtidig. Prøv igjen."
        ) from error
    return _StoredAccount(statement.id, lines_new, lines_known)


async def store_bank_accounts(
    db: AsyncSession,
    fetched: list[BankAccountFetch],
    *,
    company: Company,
    connection: CommerceConnection,
    adapter: BankConnectorAdapter,
    config: dict[str, Any],
    since: date,
    until: date,
    cursor_date: date | None = None,
    storage: DocumentStorage | None = None,
    user_id: int | None = None,
    allow_auto_post: bool = True,
    post_io_verify: Callable[[], Awaitable[None]] | None = None,
) -> SyncResult:
    """Store what :func:`fetch_bank_accounts` brought home, and settle exact KID matches."""
    name = adapter.manifest.name
    company_accounts = list(
        await db.scalars(
            select(CompanyBankAccount)
            .where(CompanyBankAccount.company_id == company.id)
            .order_by(CompanyBankAccount.is_primary.desc(), CompanyBankAccount.id.asc())
        )
    )
    if fetched and not company_accounts:
        raise InvalidConnectorConfigError(
            "Selskapet har ingen registrert bankkonto ennå. "
            f"Legg til kontonummeret fra {name} under Selskapet før du synkroniserer."
        )
    matched, warnings = _match_bank_accounts(
        fetched,
        company_accounts,
        bank_name=name,
        configured_gl=str(config.get("bank_account_code") or BANK_ACCOUNT).strip() or BANK_ACCOUNT,
    )
    # Process accounts in deterministic ascending bank_account.id order so
    # concurrent multi-account syncs never lock BankStatementLine rows in
    # opposing orders.
    matched.sort(key=lambda pair: pair[1].id)
    await release_db_before_io(db)
    entries_by_account = {
        bank_account.id: await _entries_in_nok(
            [_feed_tx_to_parsed_entry(tx) for tx in item.batch.booked]
        )
        for item, bank_account in matched
    }

    # Capture Oslo date once so snapshot preparation and DB storage agree even
    # when a sync crosses midnight (avoiding a missing-blob mismatch on ``until``).
    today = oslo_today()
    resolved_storage = storage or get_storage()
    prepared_by_account: dict[int, _PreparedSnapshot] = {}
    uploaded_keys: list[str] = []
    phase1_committed = False
    should_auto_post = False
    try:
        for item, bank_account in matched:
            prep = await _prepare_bank_snapshot(
                db,
                item,
                company=company,
                bank_account=bank_account,
                entries=entries_by_account[bank_account.id],
                adapter=adapter,
                since=since,
                until=until,
                today=today,
                storage=resolved_storage,
            )
            prepared_by_account[bank_account.id] = prep
            if prep.storage_key is not None:
                uploaded_keys.append(prep.storage_key)

        if post_io_verify is not None:
            await post_io_verify()

        locked_conn = await lock_connection_for_sync_write(
            db,
            company_id=company.id,
            connection=connection,
            pre_io_config=config,
            adapter=adapter,
        )
        should_auto_post = allow_auto_post and bool(locked_conn.auto_post) and bool(matched)
        stored: list[_StoredAccount] = []
        auto_booked = 0
        # Phase 1: store statements and BankStatementLine rows for every
        # matched account in ascending bank_account.id order BEFORE acquiring
        # any Journal/invoice locks via auto_settle_exact_kid_matches.
        for item, bank_account in matched:
            stored.append(
                await _store_account(
                    db,
                    item,
                    company=company,
                    bank_account=bank_account,
                    entries=entries_by_account[bank_account.id],
                    adapter=adapter,
                    since=since,
                    until=until,
                    today=today,
                    prepared=prepared_by_account[bank_account.id],
                    storage=resolved_storage,
                    user_id=user_id,
                )
            )

        locked_conn.last_synced_at = utc_now()
        if locked_conn.status == "error":
            locked_conn.status = "active"
        if warnings:
            locked_conn.last_sync_status = "partial"
            locked_conn.last_error_code = "unmatched_bank_account"
            locked_conn.last_error_message = warnings[0][:255]
        else:
            locked_conn.last_sync_status = "ok"
            locked_conn.last_error_code = None
            locked_conn.last_error_message = None
            live_cursor_date = parse_sync_cursor_date(locked_conn.sync_cursor)
            if live_cursor_date is None or until >= live_cursor_date:
                locked_conn.sync_cursor = until.isoformat()
        mirror_connection_sync_state(connection, locked_conn)
        await db.flush()

        # Commit Phase 1 (shielded) before running per-account auto-settlement so
        # each bank account settles in its own transaction and can never invert
        # Journal(KASSE) -> BankStatementLine/SalesDocument/SupplierInvoice locks
        # across multiple accounts (or delete committed R2 blobs on cancellation).
        if should_auto_post:

            async def _commit_phase1() -> None:
                nonlocal phase1_committed
                await db.commit()
                phase1_committed = True

            await run_uninterruptible(_commit_phase1())
    except BaseException:
        if not phase1_committed:
            await bilag_service.cleanup_orphan_blobs(db, resolved_storage, uploaded_keys)
        raise

    # Phase 2: settle exact KID matches in an independent transaction per account.
    if should_auto_post:
        for _, bank_account in matched:
            try:
                if post_io_verify is not None:
                    await post_io_verify()
                settled = await bank_service.auto_settle_exact_kid_matches(
                    db,
                    company=company,
                    bank_account_id=bank_account.id,
                    created_by_user_id=user_id,
                )
                auto_booked += settled.customer_invoices_settled + settled.supplier_invoices_settled
                await db.commit()
            except BaseException:
                await run_uninterruptible(db.rollback())
                raise

    return SyncResult(
        fetched_count=sum(len(item.batch.booked) for item, _ in matched),
        created_count=sum(account.lines_new for account in stored),
        duplicate_count=sum(account.lines_known for account in stored),
        auto_booked_count=auto_booked,
        needs_review_count=len(warnings),
        statement_ids=tuple(a.statement_id for a in stored if a.statement_id is not None),
        skipped_unbooked_count=sum(item.batch.skipped_unbooked for item in fetched),
        warnings=tuple(warnings),
    )

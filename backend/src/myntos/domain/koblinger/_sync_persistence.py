"""Locked persistence and OAuth credential helpers for commerce connector sync.

Extracted from :mod:`myntos.domain.koblinger.sync` to keep sync orchestration
modular (Rule 11) while enforcing strict ``CommerceEvent.id ASC`` row locking,
standing voucher-reversal awareness, and shielded OAuth token rotation commits.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Awaitable, Callable, Sequence
from datetime import date
from typing import Any

import httpx
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.db.session import release_db_before_io, run_uninterruptible
from myntos.domain.koblinger.adapters.base import (
    CREDENTIAL_BOUND_CONFIG_KEYS,
    BaseConnectorAdapter,
    norm_endpoint_value,
    oauth_token_expires_soon,
)
from myntos.domain.koblinger.canonical import (
    MAX_COMMERCE_MONEY,
    MAX_TRANSACTION_COUNT,
    MAX_VAT_RATE_PCT,
    ZERO,
    AuthMode,
    CanonicalCommerceEvent,
)
from myntos.domain.koblinger.errors import (
    ConnectionNotFoundError,
    ConnectorAuthError,
    ConnectorSyncError,
    InvalidConnectorConfigError,
)
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent
from myntos.domain.koblinger.service import parse_stored_credentials
from myntos.domain.ledger.models import Company, Journal, Transaction


def _contains_nul(value: Any, *, depth: int = 0) -> bool:
    """Return True if ``value`` (or any nested JSON container up to depth 8) contains ``\\x00``."""
    if value is None or depth > 8:
        return False
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, dict):
        return any(
            _contains_nul(k, depth=depth + 1) or _contains_nul(v, depth=depth + 1)
            for k, v in value.items()
        )
    if isinstance(value, (list, tuple, set)):
        return any(_contains_nul(item, depth=depth + 1) for item in value)
    return False


def validate_canonical_event_bounds(event: CanonicalCommerceEvent) -> None:
    """Ensure amounts, counts, VAT rates, and text fit PostgreSQL ``Numeric(14,2)``/``JSONB``."""
    for amount in (event.gross_sales, event.refunds, event.fees, event.net_amount):
        if not amount.is_finite() or abs(amount) > MAX_COMMERCE_MONEY:
            raise InvalidConnectorConfigError(
                "hendelsen har beløp eller antall utenfor tillatt område"
            )
    if (
        isinstance(event.transaction_count, bool)
        or event.transaction_count < 0
        or event.transaction_count > MAX_TRANSACTION_COUNT
    ):
        raise InvalidConnectorConfigError("hendelsen har beløp eller antall utenfor tillatt område")

    sale_abs_total = ZERO
    for sl in event.sales_lines:
        if not sl.gross_amount.is_finite() or abs(sl.gross_amount) > MAX_COMMERCE_MONEY:
            raise InvalidConnectorConfigError(
                "hendelsen har beløp eller antall utenfor tillatt område"
            )
        sale_abs_total += abs(sl.gross_amount)
        if sl.vat_rate_pct is not None and (
            not sl.vat_rate_pct.is_finite() or abs(sl.vat_rate_pct) > MAX_VAT_RATE_PCT
        ):
            raise InvalidConnectorConfigError(
                "hendelsen har beløp eller antall utenfor tillatt område"
            )
    fee_abs_total = ZERO
    for fl in event.fee_lines:
        if not fl.amount.is_finite() or abs(fl.amount) > MAX_COMMERCE_MONEY:
            raise InvalidConnectorConfigError(
                "hendelsen har beløp eller antall utenfor tillatt område"
            )
        fee_abs_total += abs(fl.amount)
    pay_abs_total = ZERO
    for pl in event.payment_lines:
        if not pl.amount.is_finite() or abs(pl.amount) > MAX_COMMERCE_MONEY:
            raise InvalidConnectorConfigError(
                "hendelsen har beløp eller antall utenfor tillatt område"
            )
        pay_abs_total += abs(pl.amount)
    if (
        sale_abs_total > MAX_COMMERCE_MONEY
        or fee_abs_total > MAX_COMMERCE_MONEY
        or pay_abs_total > MAX_COMMERCE_MONEY
    ):
        raise InvalidConnectorConfigError("hendelsen har beløp eller antall utenfor tillatt område")

    text_values: list[Any] = [
        event.external_event_id,
        event.provider,
        event.reference,
        event.description,
        event.currency,
        event.warnings,
        event.raw_metadata,
        *((sl.description, sl.suggested_tax_code, sl.income_account) for sl in event.sales_lines),
        *((fl.description, fl.fee_account) for fl in event.fee_lines),
        *((pl.method, pl.account_number, pl.description) for pl in event.payment_lines),
    ]
    if _contains_nul(text_values):
        raise InvalidConnectorConfigError("feltet inneholder ugyldige tegn")


def _oauth_access_token_missing(creds: dict[str, Any]) -> bool:
    return not (
        str(creds.get("access_token") or "").strip() or str(creds.get("api_key") or "").strip()
    )


async def _refresh_or_adopt_concurrent_tokens(
    db: AsyncSession,
    *,
    connection: CommerceConnection,
    adapter: BaseConnectorAdapter,
    active_creds: dict[str, Any],
    cfg: dict[str, Any],
    http_client: httpx.AsyncClient,
    settings: Any,
) -> dict[str, Any]:
    """Refresh OAuth tokens, adopting fresh DB tokens if a concurrent worker rotated them first."""
    reloaded, reloaded_raw = await reload_stored_credentials(db, connection)
    if (
        reloaded
        and reloaded != active_creds
        and not _oauth_access_token_missing(reloaded)
        and not oauth_token_expires_soon(reloaded)
    ):
        return reloaded
    refresh_input = reloaded if reloaded and reloaded != active_creds else active_creds
    try:
        refreshed_creds = await adapter.refresh_oauth_token(
            settings=settings,
            credentials=refresh_input,
            config=cfg,
            http_client=http_client,
        )
    except ConnectorAuthError:
        latest_creds, _ = await reload_stored_credentials(db, connection)
        if latest_creds and latest_creds != refresh_input:
            return latest_creds
        raise
    return await persist_refreshed_credentials(
        db,
        connection,
        refreshed_creds,
        expected_creds_raw=reloaded_raw,
    )


async def run_with_oauth_refresh[T](
    db: AsyncSession,
    *,
    connection: CommerceConnection,
    adapter: BaseConnectorAdapter,
    creds: dict[str, Any],
    cfg: dict[str, Any],
    http_client: httpx.AsyncClient,
    settings: Any,
    operation: Callable[[dict[str, Any]], Awaitable[T]],
) -> T:
    """Run ``operation(creds)``, refreshing expired OAuth tokens automatically once."""
    active_creds = dict(creds)
    can_refresh = connection.auth_mode == AuthMode.OAUTH2.value and adapter.can_refresh_oauth(
        credentials=active_creds, settings=settings
    )
    refreshed = False

    if can_refresh and (
        _oauth_access_token_missing(active_creds) or oauth_token_expires_soon(active_creds)
    ):
        active_creds = await _refresh_or_adopt_concurrent_tokens(
            db,
            connection=connection,
            adapter=adapter,
            active_creds=active_creds,
            cfg=cfg,
            http_client=http_client,
            settings=settings,
        )
        refreshed = True

    try:
        return await operation(active_creds)
    except ConnectorAuthError:
        reloaded, _ = await reload_stored_credentials(db, connection)
        if reloaded and reloaded != active_creds:
            active_creds = reloaded
            try:
                return await operation(active_creds)
            except ConnectorAuthError:
                if not can_refresh or refreshed:
                    raise
        elif not can_refresh or refreshed:
            raise
        active_creds = await _refresh_or_adopt_concurrent_tokens(
            db,
            connection=connection,
            adapter=adapter,
            active_creds=active_creds,
            cfg=cfg,
            http_client=http_client,
            settings=settings,
        )
        return await operation(active_creds)


def parse_sync_cursor_date(raw_cursor: str | None) -> date | None:
    """Parse ``CommerceConnection.sync_cursor`` ISO date prefix safely."""
    if not raw_cursor:
        return None
    try:
        return date.fromisoformat(raw_cursor.strip()[:10])
    except ValueError:
        return None


def endpoint_config_changed(
    adapter: BaseConnectorAdapter,
    old_cfg: dict[str, Any],
    new_cfg: dict[str, Any],
) -> bool:
    """Return True if any credential-bound endpoint/environment key changed."""
    endpoint_keys = CREDENTIAL_BOUND_CONFIG_KEYS | {
        spec.key for spec in adapter.manifest.config_fields if spec.kind == "url"
    }
    return any(
        norm_endpoint_value(old_cfg.get(k)) != norm_endpoint_value(new_cfg.get(k))
        for k in endpoint_keys
        if k in old_cfg or k in new_cfg
    )


async def lock_connection_for_sync_write(
    db: AsyncSession,
    *,
    company_id: int,
    connection: CommerceConnection,
    pre_io_config: dict[str, Any],
    adapter: BaseConnectorAdapter,
) -> CommerceConnection:
    """Re-lock ``CommerceConnection FOR UPDATE`` after external I/O before persisting sync data.

    Prevents stale post-I/O ORM state from un-pausing a paused connection, auto-posting
    vouchers after ``auto_post`` was disabled, crashing with 500 on a deleted connection,
    regressing ``sync_cursor``, or writing events from an old store after an endpoint change.
    """
    active_company = await db.scalar(
        select(Company.id)
        .where(
            Company.id == company_id,
            Company.closed_at.is_(None),
            Company.is_test.is_(False),
        )
        .with_for_update(key_share=True)
    )
    if active_company is None:
        raise ConnectionNotFoundError("fant ikke tilkoblingen for dette selskapet")

    locked = await db.scalar(
        select(CommerceConnection)
        .where(
            CommerceConnection.id == connection.id,
            CommerceConnection.company_id == company_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise ConnectionNotFoundError("fant ikke tilkoblingen for dette selskapet")
    if locked.status == "paused":
        raise InvalidConnectorConfigError(
            "tilkoblingen er satt på pause. Aktiver den igjen før du synkroniserer"
        )
    if endpoint_config_changed(adapter, pre_io_config, dict(locked.config_json or {})):
        raise ConnectorSyncError("tilkoblingen ble endret under synkronisering. Prøv igjen")
    return locked


def mirror_connection_sync_state(target: CommerceConnection, source: CommerceConnection) -> None:
    """Copy updated sync metadata onto caller's handle when ``source`` is a distinct instance."""
    if source is target:
        return
    target.status = source.status
    target.last_synced_at = source.last_synced_at
    target.last_sync_status = source.last_sync_status
    target.last_error_code = source.last_error_code
    target.last_error_message = source.last_error_message
    target.sync_cursor = source.sync_cursor
    target.auto_post = source.auto_post
    target.config_json = source.config_json


def _escape_like_prefix(ext_id: str) -> str:
    return ext_id[:148].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def reload_stored_credentials(
    db: AsyncSession,
    connection: CommerceConnection,
) -> tuple[dict[str, Any] | None, str | None]:
    """Read fresh stored credentials from DB and immediately release the transaction."""
    raw = await db.scalar(
        select(CommerceConnection.credentials_encrypted).where(
            CommerceConnection.id == connection.id,
            CommerceConnection.company_id == connection.company_id,
        )
    )
    await release_db_before_io(db)
    if raw is None:
        return None, None
    connection.credentials_encrypted = raw
    return parse_stored_credentials(connection), raw


def _validate_refreshed_credentials(new_creds: dict[str, Any]) -> None:
    """Reject non-ASCII or control characters in refreshed OAuth tokens before persistence."""
    for val in new_creds.values():
        if val is None:
            continue
        text = str(val)
        if text and (not text.isascii() or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)):
            raise ConnectorAuthError(
                "tilkoblingsnøkler kan bare inneholde vanlige ASCII-tegn uten linjeskift"
            )


async def persist_refreshed_credentials(
    db: AsyncSession,
    connection: CommerceConnection,
    new_creds: dict[str, Any],
    *,
    expected_creds_raw: str | None = None,
) -> dict[str, Any]:
    """Persist rotated OAuth tokens immediately under lock inside ``run_uninterruptible``.

    Providers that rotate refresh tokens immediately invalidate the old token
    on use; committing right away inside a shielded coroutine prevents a
    subsequent timeout or ``CancelledError`` from rolling back and stranding
    the connection with a dead refresh token. When ``expected_creds_raw`` is
    supplied, refuses to overwrite newer credentials already persisted by a
    concurrent reconnect, endpoint change, or sibling worker.
    """
    _validate_refreshed_credentials(new_creds)
    conn_id = connection.id
    company_id = connection.company_id
    serialized = json.dumps(new_creds)
    effective_creds: dict[str, Any] = dict(new_creds)

    async def _commit_creds() -> None:
        nonlocal effective_creds
        locked = await db.scalar(
            select(CommerceConnection)
            .where(
                CommerceConnection.id == conn_id,
                CommerceConnection.company_id == company_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked is None:
            await db.rollback()
            return
        if locked.status == "pending_oauth" or (
            expected_creds_raw is not None and locked.credentials_encrypted != expected_creds_raw
        ):
            # Another worker or admin updated/cleared credentials while refresh
            # was in flight; adopt live DB tokens rather than clobbering them.
            if locked is not connection:
                connection.credentials_encrypted = locked.credentials_encrypted
                connection.status = locked.status
            live_creds = parse_stored_credentials(locked)
            if live_creds:
                effective_creds = live_creds
            await db.rollback()
            return
        now_ts = utc_now()
        locked.credentials_encrypted = serialized
        locked.updated_at = now_ts
        if locked is not connection:
            connection.credentials_encrypted = serialized
            connection.updated_at = now_ts
        await db.commit()

    await run_uninterruptible(_commit_creds())
    return effective_creds


async def record_connection_auth_error(
    db: AsyncSession,
    connection: CommerceConnection,
    *,
    initial_creds_raw: str | None,
    error_message: str,
) -> None:
    """Record an auth failure only if no concurrent worker has already rotated credentials."""
    conn_id = connection.id
    company_id = connection.company_id
    truncated = error_message[:255]

    async def _commit_auth_err() -> None:
        locked = await db.scalar(
            select(CommerceConnection)
            .where(
                CommerceConnection.id == conn_id,
                CommerceConnection.company_id == company_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked is None:
            await db.rollback()
            return
        if locked.status == "paused":
            # Never overwrite an explicit user pause with an error state.
            if locked is not connection:
                connection.status = locked.status
            await db.rollback()
            return
        if (
            initial_creds_raw is not None
            and locked.credentials_encrypted != initial_creds_raw
            and locked.status != "error"
        ):
            # Another concurrent worker or user reconnect already persisted fresh tokens;
            # never poison a healthy connection with a stale auth error.
            if locked is not connection:
                connection.credentials_encrypted = locked.credentials_encrypted
                connection.status = locked.status
            await db.rollback()
            return
        now_ts = utc_now()
        locked.last_synced_at = now_ts
        locked.last_sync_status = "error"
        locked.status = "error"
        locked.last_error_code = "connector_auth"
        locked.last_error_message = truncated
        if locked is not connection:
            connection.last_synced_at = now_ts
            connection.last_sync_status = "error"
            connection.status = "error"
            connection.last_error_code = "connector_auth"
            connection.last_error_message = truncated
        await db.commit()

    await run_uninterruptible(_commit_auth_err())


async def record_connection_sync_error(
    db: AsyncSession,
    connection: CommerceConnection,
    *,
    error_message: str,
) -> None:
    """Persist a sync error under ``CommerceConnection FOR UPDATE`` without clobbering tokens."""
    conn_id = connection.id
    company_id = connection.company_id
    truncated = error_message[:255]

    async def _commit_sync_err() -> None:
        locked = await db.scalar(
            select(CommerceConnection)
            .where(
                CommerceConnection.id == conn_id,
                CommerceConnection.company_id == company_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked is None:
            await db.rollback()
            return
        now_ts = utc_now()
        locked.last_synced_at = now_ts
        locked.last_sync_status = "error"
        locked.last_error_code = "connector_sync"
        locked.last_error_message = truncated
        if locked is not connection:
            connection.last_synced_at = now_ts
            connection.last_sync_status = "error"
            connection.last_error_code = "connector_sync"
            connection.last_error_message = truncated
        await db.commit()

    await run_uninterruptible(_commit_sync_err())


async def lock_existing_and_adjustment_events(
    db: AsyncSession,
    *,
    company_id: int,
    connection_id: int,
    ext_ids: Sequence[str],
) -> tuple[dict[str, CommerceEvent], dict[str, list[CommerceEvent]], set[int]]:
    """Lock matched ``CommerceEvent`` parents and ``__adj_*`` children in ``id.asc()`` order.

    Prevents concurrent ``book`` / ``ignore`` / ``book_all_ready_events`` calls
    from racing or AB-BA deadlocking against ``ingest_canonical_events``, and
    detaches any stale ``booked_voucher_id`` links whose ledger voucher has
    already been reversed via audit-trail reversal.
    """
    unique_ext_ids = list(dict.fromkeys(ext_ids))
    if not unique_ext_ids:
        return {}, defaultdict(list), set()

    # Step 1 (read-only): discover matching parent IDs and any existing __adj_* children
    # so we can lock the entire combined set in one strict CommerceEvent.id ASC query.
    parent_meta = (
        await db.execute(
            select(CommerceEvent.id, CommerceEvent.external_event_id).where(
                CommerceEvent.company_id == company_id,
                CommerceEvent.connection_id == connection_id,
                CommerceEvent.external_event_id.in_(unique_ext_ids),
            )
        )
    ).all()
    if not parent_meta:
        return {}, defaultdict(list), set()

    parent_ids = [int(row_id) for row_id, _ in parent_meta]
    matched_ext_ids = [str(row_ext_id) for _, row_ext_id in parent_meta]
    like_clauses = [
        CommerceEvent.external_event_id.like(
            f"{_escape_like_prefix(eid)}__adj_%",
            escape="\\",
        )
        for eid in matched_ext_ids
    ]
    adj_ids = list(
        await db.scalars(
            select(CommerceEvent.id).where(
                CommerceEvent.company_id == company_id,
                CommerceEvent.connection_id == connection_id,
                or_(*like_clauses),
            )
        )
    )

    all_lock_ids = sorted(set(parent_ids) | {int(aid) for aid in adj_ids})
    locked_rows = list(
        await db.scalars(
            select(CommerceEvent)
            .where(
                CommerceEvent.company_id == company_id,
                CommerceEvent.connection_id == connection_id,
                CommerceEvent.id.in_(all_lock_ids),
            )
            .order_by(CommerceEvent.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )

    matched_ext_set = set(matched_ext_ids)
    existing_by_ext_id: dict[str, CommerceEvent] = {}
    adj_rows: list[CommerceEvent] = []
    for row in locked_rows:
        if row.external_event_id in matched_ext_set:
            existing_by_ext_id[row.external_event_id] = row
        else:
            adj_rows.append(row)

    # Step 2: check for any brand-new __adj_* rows committed concurrently after discovery
    # (their new serial IDs are strictly greater than prior locked IDs, keeping ASC order).
    booked_ext_ids = [
        eid
        for eid, existing in existing_by_ext_id.items()
        if existing.booked_voucher_id is not None or existing.status == "booked"
    ]
    if booked_ext_ids:
        booked_likes = [
            CommerceEvent.external_event_id.like(
                f"{_escape_like_prefix(eid)}__adj_%",
                escape="\\",
            )
            for eid in booked_ext_ids
        ]
        extra_adjs = list(
            await db.scalars(
                select(CommerceEvent)
                .where(
                    CommerceEvent.company_id == company_id,
                    CommerceEvent.connection_id == connection_id,
                    CommerceEvent.id.notin_(all_lock_ids),
                    or_(*booked_likes),
                )
                .order_by(CommerceEvent.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        if extra_adjs:
            adj_rows.extend(extra_adjs)
            adj_rows.sort(key=lambda r: r.id)

    # Step 3: detach stale links whose booked voucher was already reversed in the ledger.
    all_rows = [*existing_by_ext_id.values(), *adj_rows]
    voucher_ids = sorted(
        {row.booked_voucher_id for row in all_rows if row.booked_voucher_id is not None}
    )
    detached_reversed_ids: set[int] = set()
    if voucher_ids:
        reversed_voucher_ids = {
            int(vpk)
            for vpk in await db.scalars(
                select(Transaction.reverses_transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Journal.company_id == company_id,
                    Transaction.posted_at.is_not(None),
                    Transaction.reverses_transaction_pk.in_(voucher_ids),
                )
            )
            if vpk is not None
        }
        if reversed_voucher_ids:
            for row in all_rows:
                if row.booked_voucher_id in reversed_voucher_ids:
                    row.status = "needs_review" if row.needs_review else "pending"
                    row.booked_voucher_id = None
                    row.booked_voucher_no = None
                    row.booked_at = None
                    row.booked_by_user_id = None
                    detached_reversed_ids.add(row.id)

    prior_adjs_by_parent: dict[str, list[CommerceEvent]] = defaultdict(list)
    active_booked_ext_ids = [
        eid
        for eid, existing in existing_by_ext_id.items()
        if existing.booked_voucher_id is not None or existing.status == "booked"
    ]
    for adj_row in adj_rows:
        for eid in active_booked_ext_ids:
            if adj_row.external_event_id.startswith(f"{eid[:148]}__adj_"):
                prior_adjs_by_parent[eid].append(adj_row)
                break

    return existing_by_ext_id, prior_adjs_by_parent, detached_reversed_ids

"""Sync orchestration, deduplicated ingestion, webhook intake, and aligned background sweeps.

All outbound provider HTTP calls use :func:`~myntos.domain.webhooks.ssrf.build_ssrf_transport`
with ``follow_redirects=False`` to protect against SSRF and DNS rebinding. Periodic
sweeps align onto shared UTC wall-clock ticks via :mod:`myntos.core.schedule` so
serverless PostgreSQL (Neon 5-minute scale-to-zero) sleeps cleanly between windows.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import date, timedelta
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.core.clock import OSLO, as_utc, oslo_today, utc_now
from myntos.core.config import get_settings
from myntos.core.schedule import seconds_until_aligned_tick
from myntos.db.session import release_db_before_io
from myntos.domain.koblinger._adjustments import (
    build_booked_event_adjustment as _build_booked_event_adjustment,
)
from myntos.domain.koblinger._adjustments import (
    event_totals_differ as _event_totals_differ,
)
from myntos.domain.koblinger._sync_persistence import (
    endpoint_config_changed as _endpoint_config_changed,
)
from myntos.domain.koblinger._sync_persistence import (
    lock_connection_for_sync_write as _lock_connection_for_sync_write,
)
from myntos.domain.koblinger._sync_persistence import (
    lock_existing_and_adjustment_events as _lock_existing_and_adjustment_events,
)
from myntos.domain.koblinger._sync_persistence import (
    mirror_connection_sync_state as _mirror_connection_sync_state,
)
from myntos.domain.koblinger._sync_persistence import (
    parse_sync_cursor_date as _parse_sync_cursor_date,
)
from myntos.domain.koblinger._sync_persistence import (
    record_connection_auth_error as _record_connection_auth_error,
)
from myntos.domain.koblinger._sync_persistence import (
    record_connection_sync_error as _record_connection_sync_error,
)
from myntos.domain.koblinger._sync_persistence import (
    run_with_oauth_refresh as _run_with_oauth_refresh_impl,
)
from myntos.domain.koblinger._sync_persistence import (
    validate_canonical_event_bounds as _validate_canonical_event_bounds,
)
from myntos.domain.koblinger._sync_result import SyncResult
from myntos.domain.koblinger.adapters import (
    BaseConnectorAdapter,
    ConnectionTestResult,
    get_adapter,
)
from myntos.domain.koblinger.adapters.bank import BankConnectorAdapter
from myntos.domain.koblinger.adapters.base import ConnectorEventBatch
from myntos.domain.koblinger.bank_connection_sync import (
    fetch_bank_accounts,
    store_bank_accounts,
)
from myntos.domain.koblinger.booking import book_commerce_event, plan_canonical_voucher
from myntos.domain.koblinger.canonical import (
    CanonicalCommerceEvent,
    EventKind,
    serialize_canonical_event,
)
from myntos.domain.koblinger.errors import (
    GENERIC_BOOKING_ERROR as _GENERIC_BOOKING_ERROR,
)
from myntos.domain.koblinger.errors import (
    ConnectionNotFoundError,
    ConnectorAuthError,
    ConnectorSyncError,
    InvalidConnectorConfigError,
    KoblingerError,
)
from myntos.domain.koblinger.errors import (
    is_safe_domain_error as _is_safe_domain_error,
)
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent
from myntos.domain.koblinger.service import parse_stored_credentials
from myntos.domain.ledger.errors import LedgerError
from myntos.domain.ledger.models import Company
from myntos.domain.webhooks.errors import InvalidWebhookUrlError
from myntos.domain.webhooks.ssrf import build_ssrf_transport
from myntos.storage.base import DocumentStorage

logger = logging.getLogger(__name__)

_HTTP_TIMEOUT_SECONDS = 25.0
_MAX_SYNC_WINDOW_DAYS = 90
_MIN_SYNC_DATE = date(1971, 1, 1)
_MAX_SYNC_DATE = date(9998, 12, 31)


def build_connector_http_client() -> httpx.AsyncClient:
    """Create an SSRF-hardened async HTTP client for outbound provider API calls."""
    return httpx.AsyncClient(
        transport=build_ssrf_transport(),
        follow_redirects=False,
        trust_env=False,
        timeout=httpx.Timeout(_HTTP_TIMEOUT_SECONDS),
        headers={"User-Agent": "Myntos-Connectors/1.0 (+https://myntos.no)"},
    )


async def _run_with_oauth_refresh[T](
    db: AsyncSession,
    *,
    connection: CommerceConnection,
    adapter: BaseConnectorAdapter,
    creds: dict[str, Any],
    cfg: dict[str, Any],
    http_client: httpx.AsyncClient,
    operation: Callable[[dict[str, Any]], Awaitable[T]],
) -> T:
    """Run ``operation(creds)``, refreshing expired OAuth tokens automatically once."""
    return await _run_with_oauth_refresh_impl(
        db,
        connection=connection,
        adapter=adapter,
        creds=creds,
        cfg=cfg,
        http_client=http_client,
        settings=get_settings(),
        operation=operation,
    )


async def test_connection_live(
    *,
    provider: str,
    credentials: dict[str, Any],
    config: dict[str, Any],
    http_client: httpx.AsyncClient | None = None,
) -> ConnectionTestResult:
    """Run a live provider connectivity test without persisting anything."""
    adapter = get_adapter(provider)
    owns_client = http_client is None
    client = http_client or build_connector_http_client()
    try:
        return await adapter.test_connection(
            credentials=credentials, config=config, http_client=client
        )
    except InvalidWebhookUrlError as err:
        raise ConnectorSyncError(
            f"blokkerte usikker adresse hos {adapter.manifest.name}: {err}"
        ) from err
    except httpx.HTTPError as err:
        raise ConnectorSyncError(
            f"fikk ikke kontakt med {adapter.manifest.name}: {type(err).__name__}"
        ) from err
    finally:
        if owns_client:
            await client.aclose()


async def test_saved_connection_live(
    db: AsyncSession,
    *,
    connection: CommerceConnection,
    http_client: httpx.AsyncClient | None = None,
) -> ConnectionTestResult:
    """Test a persisted connection, refreshing and saving rotated OAuth tokens if needed."""
    adapter = get_adapter(connection.provider)
    creds = parse_stored_credentials(connection)
    cfg = dict(connection.config_json or {})
    await release_db_before_io(db)
    owns_client = http_client is None
    client = http_client or build_connector_http_client()
    try:
        return await _run_with_oauth_refresh(
            db,
            connection=connection,
            adapter=adapter,
            creds=creds,
            cfg=cfg,
            http_client=client,
            operation=lambda active_creds: adapter.test_connection(
                credentials=active_creds, config=cfg, http_client=client
            ),
        )
    except InvalidWebhookUrlError as err:
        raise ConnectorSyncError(
            f"blokkerte usikker adresse hos {adapter.manifest.name}: {err}"
        ) from err
    except httpx.HTTPError as err:
        raise ConnectorSyncError(
            f"fikk ikke kontakt med {adapter.manifest.name}: {type(err).__name__}"
        ) from err
    finally:
        if owns_client:
            await client.aclose()


async def ingest_canonical_events(
    db: AsyncSession,
    *,
    company: Company,
    connection: CommerceConnection,
    events: list[CanonicalCommerceEvent],
    update_unbooked_daily: bool = False,
    allow_auto_post: bool = True,
) -> SyncResult:
    """Deduplicate, store, evaluate review status, and optionally auto-book canonical events."""
    if not events:
        return SyncResult(
            fetched_count=0,
            created_count=0,
            duplicate_count=0,
            auto_booked_count=0,
            needs_review_count=0,
        )

    for ev in events:
        _validate_canonical_event_bounds(ev)

    manifest = get_adapter(connection.provider).manifest
    day_prefix, order_prefix = manifest.day_event_prefix, manifest.order_event_prefix
    # Sums for a whole trading day can still grow until midnight.
    settles_per_day = manifest.settles_per_day
    ext_ids = [ev.external_event_id[:160] for ev in events]
    (
        existing_by_ext_id,
        prior_adjs_by_parent,
        detached_reversed_ids,
    ) = await _lock_existing_and_adjustment_events(
        db,
        company_id=company.id,
        connection_id=connection.id,
        ext_ids=ext_ids,
    )

    # For providers that support BOTH daily order polling and per-order webhooks, track
    # existing event_ids on the same trading days so overlapping daily summaries and
    # single-order webhooks never auto-post twice.
    existing_same_day_ids: dict[date, set[str]] = {}
    if day_prefix and order_prefix:
        event_dates = sorted({ev.event_date for ev in events})
        day_rows = await db.execute(
            select(CommerceEvent.event_date, CommerceEvent.external_event_id).where(
                CommerceEvent.company_id == company.id,
                CommerceEvent.connection_id == connection.id,
                CommerceEvent.event_date.in_(event_dates),
                CommerceEvent.status != "ignored",
            )
        )
        for ev_date, ev_ext_id in day_rows.tuples():
            existing_same_day_ids.setdefault(ev_date, set()).add(ev_ext_id)

    created = 0
    duplicates = 0
    auto_booked = 0
    needs_review = 0
    event_ids: list[int] = []
    auto_book_candidates: list[CommerceEvent] = []
    seen_in_batch: set[str] = set()
    today_oslo = oslo_today()

    for canonical in events:
        ext_id = canonical.external_event_id[:160]
        if ext_id in seen_in_batch:
            duplicates += 1
            continue
        seen_in_batch.add(ext_id)

        effective_canonical = canonical
        effective_ext_id = ext_id
        existing_row = existing_by_ext_id.get(ext_id)
        if existing_row is not None:
            is_daily_agg = settles_per_day or canonical.kind is EventKind.DAILY_SALES
            is_unbooked = (
                existing_row.status in {"pending", "needs_review"}
                and existing_row.booked_voucher_id is None
            )
            totals_changed = _event_totals_differ(existing_row, canonical)
            can_refresh_daily = (
                update_unbooked_daily and is_daily_agg and is_unbooked and totals_changed
            )
            # Refresh unbooked single-order webhook events when an order update adds a refund.
            can_refresh_order = (
                bool(order_prefix)
                and ext_id.startswith(order_prefix)
                and is_unbooked
                and totals_changed
            )
            # Allow a full polled settlement (with balance transactions & fees)
            # to upgrade an earlier unbooked webhook stub (transaction_count == 0).
            can_refresh_settlement_stub = (
                update_unbooked_daily
                and canonical.kind is EventKind.SETTLEMENT
                and existing_row.event_kind == EventKind.SETTLEMENT.value
                and is_unbooked
                and existing_row.transaction_count == 0
                and canonical.transaction_count > 0
            )
            if can_refresh_daily or can_refresh_order or can_refresh_settlement_stub:
                row = existing_row
                row.event_date = canonical.event_date
                row.reference = canonical.reference[:64]
                row.description = canonical.description[:255]
                row.currency = canonical.currency[:8]
                row.gross_sales = canonical.gross_sales
                row.refunds = canonical.refunds
                row.fees = canonical.fees
                row.net_amount = canonical.net_amount
                row.transaction_count = canonical.transaction_count
                row.canonical_payload = serialize_canonical_event(canonical)
                row.warnings_json = list(canonical.warnings)
                row.needs_review = canonical.needs_review
                row.status = "needs_review" if canonical.needs_review else "pending"
                row.error_message = None
                await db.flush()
                event_ids.append(row.id)
            elif existing_row.booked_voucher_id is not None or existing_row.status == "booked":
                adj_result = _build_booked_event_adjustment(
                    ext_id=ext_id,
                    existing_row=existing_row,
                    prior_adj_rows=prior_adjs_by_parent.get(ext_id, []),
                    canonical=canonical,
                )
                if adj_result is None:
                    duplicates += 1
                    continue
                effective_canonical, target_adj_row = adj_result
                effective_ext_id = effective_canonical.external_event_id[:160]
                if target_adj_row is not None:
                    row = target_adj_row
                    row.event_date = effective_canonical.event_date
                    row.reference = effective_canonical.reference[:64]
                    row.description = effective_canonical.description[:255]
                    row.currency = effective_canonical.currency[:8]
                    row.gross_sales = effective_canonical.gross_sales
                    row.refunds = effective_canonical.refunds
                    row.fees = effective_canonical.fees
                    row.net_amount = effective_canonical.net_amount
                    row.transaction_count = effective_canonical.transaction_count
                    row.canonical_payload = serialize_canonical_event(effective_canonical)
                    row.warnings_json = list(effective_canonical.warnings)
                    row.needs_review = effective_canonical.needs_review
                    row.status = "needs_review" if effective_canonical.needs_review else "pending"
                    row.error_message = None
                    await db.flush()
                    event_ids.append(row.id)
                else:
                    row = CommerceEvent(
                        company_id=company.id,
                        connection_id=connection.id,
                        provider=effective_canonical.provider,
                        external_event_id=effective_ext_id,
                        event_kind=effective_canonical.kind.value,
                        event_date=effective_canonical.event_date,
                        reference=effective_canonical.reference[:64],
                        description=effective_canonical.description[:255],
                        currency=effective_canonical.currency[:8],
                        gross_sales=effective_canonical.gross_sales,
                        refunds=effective_canonical.refunds,
                        fees=effective_canonical.fees,
                        net_amount=effective_canonical.net_amount,
                        transaction_count=effective_canonical.transaction_count,
                        canonical_payload=serialize_canonical_event(effective_canonical),
                        status="needs_review" if effective_canonical.needs_review else "pending",
                        needs_review=effective_canonical.needs_review,
                        warnings_json=list(effective_canonical.warnings),
                    )
                    try:
                        async with db.begin_nested():
                            db.add(row)
                            await db.flush()
                    except IntegrityError:
                        duplicates += 1
                        continue
                    prior_adjs_by_parent[ext_id].append(row)
                    created += 1
                    event_ids.append(row.id)
            else:
                duplicates += 1
                continue
        else:
            row = CommerceEvent(
                company_id=company.id,
                connection_id=connection.id,
                provider=effective_canonical.provider,
                external_event_id=effective_ext_id,
                event_kind=effective_canonical.kind.value,
                event_date=effective_canonical.event_date,
                reference=effective_canonical.reference[:64],
                description=effective_canonical.description[:255],
                currency=effective_canonical.currency[:8],
                gross_sales=effective_canonical.gross_sales,
                refunds=effective_canonical.refunds,
                fees=effective_canonical.fees,
                net_amount=effective_canonical.net_amount,
                transaction_count=effective_canonical.transaction_count,
                canonical_payload=serialize_canonical_event(effective_canonical),
                status="needs_review" if effective_canonical.needs_review else "pending",
                needs_review=effective_canonical.needs_review,
                warnings_json=list(effective_canonical.warnings),
            )
            try:
                async with db.begin_nested():
                    db.add(row)
                    await db.flush()
            except IntegrityError:
                # Concurrent retry inserted the exact same external_event_id first.
                duplicates += 1
                continue
            created += 1
            event_ids.append(row.id)

        overlap_warnings: list[str] = []
        if day_prefix and order_prefix:
            same_day_existing = existing_same_day_ids.setdefault(
                effective_canonical.event_date, set()
            )
            if effective_ext_id.startswith(day_prefix) and any(
                other.startswith(order_prefix) for other in same_day_existing
            ):
                overlap_warnings.append(
                    "Det finnes allerede enkeltordrer mottatt via webhook for denne dagen. "
                    "Kontroller før bokføring for å unngå dobbeltføring."
                )
            elif effective_ext_id.startswith(order_prefix) and any(
                other.startswith(day_prefix) for other in same_day_existing
            ):
                overlap_warnings.append(
                    "Det finnes allerede et samlet dagssalg for denne dagen. "
                    "Kontroller før bokføring for å unngå dobbeltføring."
                )
            same_day_existing.add(effective_ext_id)

        # Evaluate full voucher plan (VAT registration, missing VAT rates, period locks, balance)
        # so the queue status immediately reflects whether human confirmation is needed.
        try:
            preview, _, _ = await plan_canonical_voucher(
                db,
                company,
                row,
                config=connection.config_json or {},
                for_booking=False,
            )
        except (LedgerError, KoblingerError) as err:
            row.warnings_json = list(
                dict.fromkeys([*effective_canonical.warnings, *overlap_warnings, str(err)])
            )
            row.needs_review = True
            row.status = "needs_review"
            row.error_message = str(err)[:255]
            needs_review += 1
            continue

        all_warnings = list(
            dict.fromkeys([*preview.warnings, *preview.blocking_reasons, *overlap_warnings])
        )
        row.warnings_json = all_warnings
        row.needs_review = (
            effective_canonical.needs_review
            or preview.needs_review
            or not preview.can_book
            or bool(overlap_warnings)
        )
        row.status = "needs_review" if row.needs_review else "pending"

        # Never auto-post an in-progress Norwegian calendar day's daily aggregate:
        # freezing today's partial revenue as an immutable voucher would drop later orders.
        is_open_daily_sales = (
            settles_per_day or effective_canonical.kind is EventKind.DAILY_SALES
        ) and effective_canonical.event_date >= today_oslo
        can_auto = (
            allow_auto_post
            and connection.auto_post
            and preview.can_auto_book
            and not overlap_warnings
            and not is_open_daily_sales
            and row.id not in detached_reversed_ids
        )
        if can_auto:
            auto_book_candidates.append(row)
        elif row.needs_review:
            needs_review += 1

    # Phase 2: pre-lock all auto-book candidate CommerceEvent rows in ascending
    # ID order BEFORE any Journal(BILAG) lock is taken by book_commerce_event,
    # eliminating AB-BA CommerceEvent <-> Journal(BILAG) deadlocks.
    if auto_book_candidates:
        candidate_ids = sorted({row.id for row in auto_book_candidates})
        locked_candidates = list(
            await db.scalars(
                select(CommerceEvent)
                .where(
                    CommerceEvent.company_id == company.id,
                    CommerceEvent.id.in_(candidate_ids),
                )
                .order_by(CommerceEvent.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        locked_by_id = {ev.id: ev for ev in locked_candidates}
        ordered_candidates = [
            locked_by_id[row.id]
            for row in auto_book_candidates
            if row.id in locked_by_id
            and locked_by_id[row.id].status == "pending"
            and not locked_by_id[row.id].needs_review
        ]
        for row in ordered_candidates:
            try:
                async with db.begin_nested():
                    await book_commerce_event(
                        db,
                        company=company,
                        connection=connection,
                        event_row=row,
                        user=None,
                        auto_booked=True,
                    )
                auto_booked += 1
            except Exception as err:
                # Savepoint rolled back cleanly; never poison the session or leak internal details.
                if _is_safe_domain_error(err):
                    logger.warning(
                        "Auto-booking skipped for commerce event %s (%s)",
                        row.id,
                        type(err).__name__,
                    )
                    safe_msg = str(err)[:255]
                else:
                    logger.exception("Unexpected error auto-booking commerce event %s", row.id)
                    safe_msg = _GENERIC_BOOKING_ERROR
                row.needs_review = True
                row.status = "needs_review"
                row.error_message = safe_msg
                needs_review += 1

    await db.flush()
    return SyncResult(
        fetched_count=len(events),
        created_count=created,
        duplicate_count=duplicates,
        auto_booked_count=auto_booked,
        needs_review_count=needs_review,
        event_ids=tuple(event_ids),
    )


async def _fetch_or_record_error[T](
    db: AsyncSession,
    *,
    connection: CommerceConnection,
    adapter: BaseConnectorAdapter,
    creds: dict[str, Any],
    cfg: dict[str, Any],
    http_client: httpx.AsyncClient,
    operation: Callable[[dict[str, Any]], Awaitable[T]],
) -> T:
    """Fetch from the provider, and leave a failure on the connection where the user can see it."""
    initial_creds_raw = connection.credentials_encrypted
    try:
        return await _run_with_oauth_refresh(
            db,
            connection=connection,
            adapter=adapter,
            creds=creds,
            cfg=cfg,
            http_client=http_client,
            operation=operation,
        )
    except ConnectorAuthError as err:
        await _record_connection_auth_error(
            db,
            connection,
            initial_creds_raw=initial_creds_raw,
            error_message=str(err),
        )
        raise
    except (ConnectorSyncError, InvalidWebhookUrlError, httpx.HTTPError) as err:
        if isinstance(err, httpx.HTTPError):
            safe_error = f"fikk ikke kontakt med {adapter.manifest.name}: {type(err).__name__}"
        elif isinstance(err, InvalidWebhookUrlError):
            safe_error = f"blokkerte usikker adresse hos {adapter.manifest.name}: {err}"
        else:
            safe_error = str(err)
        await _record_connection_sync_error(db, connection, error_message=safe_error)
        if isinstance(err, (httpx.HTTPError, InvalidWebhookUrlError)):
            raise ConnectorSyncError(safe_error) from err
        raise


async def sync_connection(
    db: AsyncSession,
    *,
    company: Company,
    connection: CommerceConnection,
    since: date | None = None,
    until: date | None = None,
    http_client: httpx.AsyncClient | None = None,
    allow_auto_post: bool = True,
    storage: DocumentStorage | None = None,
    user_id: int | None = None,
    post_io_verify: Callable[[], Awaitable[None]] | None = None,
) -> SyncResult:
    """Pull events from ``connection``'s provider API and ingest them canonically."""
    adapter = get_adapter(connection.provider)
    if connection.status == "paused":
        raise InvalidConnectorConfigError(
            "tilkoblingen er satt på pause. Aktiver den igjen før du synkroniserer"
        )
    if not adapter.manifest.supports_polling:
        connection.last_synced_at = utc_now()
        connection.last_sync_status = "ok"
        await db.flush()
        return SyncResult(0, 0, 0, 0, 0)

    today = oslo_today()
    cfg = dict(connection.config_json or {})
    if until is not None:
        target_until = until
    elif adapter.produces_daily_aggregates(cfg):
        # Automatic polling of sums for a whole day only covers closed Norwegian calendar
        # days, so mid-day syncs never freeze partial-day revenue.
        target_until = today - timedelta(days=1)
    else:
        target_until = today

    cursor_date = _parse_sync_cursor_date(connection.sync_cursor)

    if since is not None:
        effective_since = since
    elif cursor_date is not None:
        # Resume from the last SUCCESSFUL sync cursor (with 2-day overlap) rather than
        # last_synced_at, so outages longer than 2 days never silently drop missed sales.
        effective_since = cursor_date - timedelta(days=2)
    elif connection.last_synced_at is not None and connection.last_sync_status == "ok":
        effective_since = as_utc(connection.last_synced_at).astimezone(OSLO).date() - timedelta(
            days=2
        )
    else:
        effective_since = target_until - timedelta(days=30)

    effective_until = target_until
    max_auto_window = min(adapter.manifest.max_catch_up_days, _MAX_SYNC_WINDOW_DAYS)
    if (
        since is None
        and until is None
        and (effective_until - effective_since).days > max_auto_window
    ):
        # Catch up multi-week/month outages in bounded chunks without failing or dropping days.
        effective_until = effective_since + timedelta(days=max_auto_window)

    if effective_since > effective_until:
        effective_since = effective_until
    if effective_since < _MIN_SYNC_DATE or effective_until > _MAX_SYNC_DATE:
        raise InvalidConnectorConfigError(
            "ugyldig synkroniseringsdato (må være mellom 1971-01-01 og 9998-12-31)"
        )
    if (effective_until - effective_since).days > _MAX_SYNC_WINDOW_DAYS:
        raise InvalidConnectorConfigError(
            f"synkroniseringsperioden kan være høyst {_MAX_SYNC_WINDOW_DAYS} dager om gangen"
        )

    creds = parse_stored_credentials(connection)
    if connection.auth_mode in {"api_key", "oauth2"} and not creds:
        missing_msg = (
            "tilkoblingen mangler lagrede tilgangsnøkler. "
            "Legg inn nøkler på nytt under Tilkoblinger"
        )
        if connection.status == "active":
            await _record_connection_auth_error(
                db,
                connection,
                initial_creds_raw=connection.credentials_encrypted,
                error_message=missing_msg,
            )
        raise ConnectorAuthError(missing_msg)

    # Release the DB transaction before slow external provider HTTP I/O so an
    # unresponsive merchant store cannot pin a Neon pool connection open.
    await release_db_before_io(db)
    owns_client = http_client is None
    client = http_client or build_connector_http_client()
    try:
        if isinstance(adapter, BankConnectorAdapter):
            fetched = await _fetch_or_record_error(
                db,
                connection=connection,
                adapter=adapter,
                creds=creds,
                cfg=cfg,
                http_client=client,
                operation=lambda active_creds: fetch_bank_accounts(
                    adapter,
                    credentials=active_creds,
                    config=cfg,
                    since=effective_since,
                    until=effective_until,
                    http_client=client,
                ),
            )
            return await store_bank_accounts(
                db,
                fetched,
                company=company,
                connection=connection,
                adapter=adapter,
                config=cfg,
                since=effective_since,
                until=effective_until,
                cursor_date=cursor_date,
                storage=storage,
                user_id=user_id,
                allow_auto_post=allow_auto_post,
                post_io_verify=post_io_verify,
            )
        canonical_events = await _fetch_or_record_error(
            db,
            connection=connection,
            adapter=adapter,
            creds=creds,
            cfg=cfg,
            http_client=client,
            operation=lambda active_creds: adapter.fetch_events(
                credentials=active_creds,
                config=cfg,
                since=effective_since,
                until=effective_until,
                http_client=client,
            ),
        )
    finally:
        if owns_client:
            await client.aclose()

    if isinstance(canonical_events, ConnectorEventBatch):
        fetch_truncated = canonical_events.truncated
        fetch_advance_cursor = canonical_events.advance_cursor and not canonical_events.truncated
        fetch_cursor_until = canonical_events.cursor_until
    else:
        fetch_truncated = False
        fetch_advance_cursor = True
        fetch_cursor_until = None

    if post_io_verify is not None:
        await post_io_verify()

    locked_conn = await _lock_connection_for_sync_write(
        db,
        company_id=company.id,
        connection=connection,
        pre_io_config=cfg,
        adapter=adapter,
    )
    result = await ingest_canonical_events(
        db,
        company=company,
        connection=locked_conn,
        events=canonical_events,
        update_unbooked_daily=True,
        allow_auto_post=allow_auto_post,
    )
    locked_conn.last_synced_at = utc_now()
    locked_conn.last_sync_status = (
        "partial" if (fetch_truncated or not fetch_advance_cursor) else "ok"
    )
    if locked_conn.status == "error":
        locked_conn.status = "active"
    locked_conn.last_error_code = None
    locked_conn.last_error_message = None
    if fetch_advance_cursor:
        next_cursor = (
            min(effective_until, fetch_cursor_until)
            if fetch_cursor_until is not None
            else effective_until
        )
        live_cursor_date = _parse_sync_cursor_date(locked_conn.sync_cursor)
        if live_cursor_date is None or next_cursor >= live_cursor_date:
            locked_conn.sync_cursor = next_cursor.isoformat()
    _mirror_connection_sync_state(connection, locked_conn)
    await db.flush()
    return result


async def process_inbound_webhook(
    db: AsyncSession,
    *,
    public_id: str,
    headers: dict[str, str],
    raw_body: bytes,
) -> SyncResult:
    """Verify and ingest an inbound webhook addressed to ``public_id``."""
    cleaned_public_id = public_id.strip()
    if (
        not cleaned_public_id
        or len(cleaned_public_id) > 48
        or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in cleaned_public_id)
    ):
        raise ConnectionNotFoundError("ukjent eller pauset webhook-tilkobling")
    conn = await db.scalar(
        select(CommerceConnection).where(CommerceConnection.public_id == cleaned_public_id)
    )
    if conn is None or conn.status not in {"active", "error"}:
        raise ConnectionNotFoundError("ukjent eller pauset webhook-tilkobling")
    if not conn.webhook_secret_encrypted:
        raise ConnectorAuthError("webhook-signeringshemmelighet er ikke konfigurert")

    company = await db.scalar(
        select(Company).where(
            Company.id == conn.company_id,
            Company.closed_at.is_(None),
            Company.is_test.is_(False),
        )
    )
    if company is None:
        raise ConnectionNotFoundError("selskapet for denne tilkoblingen er ikke aktivt")

    adapter = get_adapter(conn.provider)
    verified_secret = conn.webhook_secret_encrypted
    pre_verify_cfg = dict(conn.config_json or {})
    lower_headers = {k.lower(): v for k, v in headers.items()}
    events = adapter.verify_and_parse_webhook(
        headers=lower_headers,
        raw_body=raw_body,
        webhook_secret=verified_secret,
        credentials=parse_stored_credentials(conn),
        config=pre_verify_cfg,
    )
    # Lock Company -> CommerceConnection BEFORE ingest_canonical_events locks
    # CommerceEvent so every webhook provider obeys the same canonical lock
    # order as delete_connection and sync_connection (no AB-BA deadlock and no
    # stale-status auto-posting on concurrently paused/repointed connections).
    locked_company = await db.scalar(
        select(Company)
        .where(
            Company.id == company.id,
            Company.closed_at.is_(None),
            Company.is_test.is_(False),
        )
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if locked_company is None:
        raise ConnectionNotFoundError("selskapet for denne tilkoblingen er ikke aktivt")
    locked_conn = await db.scalar(
        select(CommerceConnection)
        .where(
            CommerceConnection.id == conn.id,
            CommerceConnection.company_id == locked_company.id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_conn is None or locked_conn.status not in {"active", "error"}:
        raise ConnectionNotFoundError("ukjent eller pauset webhook-tilkobling")
    if locked_conn.webhook_secret_encrypted != verified_secret:
        raise ConnectorAuthError("ugyldig webhook-signatur")
    if _endpoint_config_changed(adapter, pre_verify_cfg, dict(locked_conn.config_json or {})):
        raise ConnectionNotFoundError("ukjent eller pauset webhook-tilkobling")

    result = await ingest_canonical_events(
        db, company=locked_company, connection=locked_conn, events=events
    )
    # Keep ``last_synced_at`` dedicated to scheduled/manual polls on polling-capable
    # providers so frequent webhooks never starve periodic catch-up sweeps.
    if not adapter.manifest.supports_polling:
        locked_conn.last_synced_at = utc_now()
        locked_conn.last_sync_status = "ok"
        if locked_conn.status == "error":
            locked_conn.status = "active"
        locked_conn.last_error_code = None
        locked_conn.last_error_message = None
        _mirror_connection_sync_state(conn, locked_conn)
    await db.flush()
    return result


async def sweep_due_connections(
    session_factory: async_sessionmaker[AsyncSession],
) -> int:
    """Sync all active polling connections whose ``sync_interval_minutes`` has elapsed.

    Uses short per-connection sessions so external HTTP I/O never holds a single
    database transaction open across all tenants.
    """
    now = utc_now()
    async with session_factory() as db:
        due_ids = [
            (conn.id, conn.company_id)
            for conn in await db.scalars(
                select(CommerceConnection)
                .join(Company, Company.id == CommerceConnection.company_id)
                .where(
                    CommerceConnection.status == "active",
                    CommerceConnection.sync_interval_minutes > 0,
                    Company.closed_at.is_(None),
                    Company.is_test.is_(False),
                )
            )
            if conn.last_synced_at is None
            or (now - as_utc(conn.last_synced_at)) >= timedelta(minutes=conn.sync_interval_minutes)
        ]

    if not due_ids:
        return 0

    synced = 0
    for conn_id, company_id in due_ids:
        try:
            async with session_factory() as db:
                company = await db.scalar(
                    select(Company).where(
                        Company.id == company_id,
                        Company.closed_at.is_(None),
                        Company.is_test.is_(False),
                    )
                )
                conn = await db.scalar(
                    select(CommerceConnection).where(
                        CommerceConnection.id == conn_id,
                        CommerceConnection.company_id == company_id,
                    )
                )
                if company is None or conn is None or conn.status != "active":
                    continue
                # Fresh HTTP client per tenant prevents any Set-Cookie bleed across companies.
                async with build_connector_http_client() as http_client:
                    await sync_connection(
                        db, company=company, connection=conn, http_client=http_client
                    )
                await db.commit()
                synced += 1
        except KoblingerError as err:
            logger.warning(
                "Commerce connector sweep failed for connection_id=%s (%s)",
                conn_id,
                type(err).__name__,
            )
        except Exception:
            logger.exception(
                "Unexpected error during commerce connector sweep for connection_id=%s",
                conn_id,
            )
    return synced


async def sweep_regularly(
    sessions: Callable[[], async_sessionmaker[AsyncSession]],
) -> None:
    """Wall-clock aligned background loop for periodic commerce connector syncs."""
    while True:
        interval = get_settings().connector_sweep_interval_seconds
        if interval <= 0:
            return
        await asyncio.sleep(seconds_until_aligned_tick(interval))
        try:
            count = await sweep_due_connections(sessions())
            if count:
                logger.info("Synced %d due third-party commerce connection(s)", count)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Commerce connector background sweep failed")

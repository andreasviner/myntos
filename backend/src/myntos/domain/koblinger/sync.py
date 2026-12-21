"""Sync orchestration, deduplicated ingestion, webhook intake, and aligned background sweeps.

All outbound provider HTTP calls use :func:`~myntos.domain.webhooks.ssrf.build_ssrf_transport`
with ``follow_redirects=False`` to protect against SSRF and DNS rebinding. Periodic
sweeps align onto shared UTC wall-clock ticks via :mod:`myntos.core.schedule` so
serverless PostgreSQL (Neon 5-minute scale-to-zero) sleeps cleanly between windows.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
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
from myntos.domain.koblinger.adapters import ConnectionTestResult, get_adapter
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

logger = logging.getLogger(__name__)

_HTTP_TIMEOUT_SECONDS = 25.0
_MAX_SYNC_WINDOW_DAYS = 90
_DAILY_ORDER_OVERLAP_PROVIDERS = frozenset({"shopify", "woocommerce"})


@dataclass(frozen=True)
class SyncResult:
    """Summary of one manual, scheduled, or webhook-triggered ingestion run."""

    fetched_count: int
    created_count: int
    duplicate_count: int
    auto_booked_count: int
    needs_review_count: int
    event_ids: tuple[int, ...] = ()


def build_connector_http_client() -> httpx.AsyncClient:
    """Create an SSRF-hardened async HTTP client for outbound provider API calls."""
    return httpx.AsyncClient(
        transport=build_ssrf_transport(),
        follow_redirects=False,
        trust_env=False,
        timeout=httpx.Timeout(_HTTP_TIMEOUT_SECONDS),
        headers={"User-Agent": "Myntos-Connectors/1.0 (+https://myntos.no)"},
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


def _is_daily_aggregate_id(provider: str, external_event_id: str) -> bool:
    return external_event_id.startswith(("shopify_day_", "woo_day_")) and (
        provider in _DAILY_ORDER_OVERLAP_PROVIDERS
    )


def _is_single_order_id(provider: str, external_event_id: str) -> bool:
    return external_event_id.startswith(("shopify_order_", "woo_order_")) and (
        provider in _DAILY_ORDER_OVERLAP_PROVIDERS
    )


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

    ext_ids = [ev.external_event_id[:160] for ev in events]
    existing_by_ext_id: dict[str, CommerceEvent] = {
        row.external_event_id: row
        for row in await db.scalars(
            select(CommerceEvent).where(
                CommerceEvent.company_id == company.id,
                CommerceEvent.connection_id == connection.id,
                CommerceEvent.external_event_id.in_(ext_ids),
            )
        )
    }

    # For providers that support BOTH daily order polling and per-order webhooks
    # (Shopify, WooCommerce), track existing event_ids on the same trading days so
    # overlapping daily summaries and single-order webhooks never auto-post twice.
    existing_same_day_ids: dict[date, set[str]] = {}
    if connection.provider in _DAILY_ORDER_OVERLAP_PROVIDERS:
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
    seen_in_batch: set[str] = set()
    today_oslo = oslo_today()

    for canonical in events:
        ext_id = canonical.external_event_id[:160]
        if ext_id in seen_in_batch:
            duplicates += 1
            continue
        seen_in_batch.add(ext_id)

        existing_row = existing_by_ext_id.get(ext_id)
        if existing_row is not None:
            can_refresh_daily = (
                update_unbooked_daily
                and canonical.kind is EventKind.DAILY_SALES
                and existing_row.event_kind == EventKind.DAILY_SALES.value
                and existing_row.status in {"pending", "needs_review"}
                and existing_row.booked_voucher_id is None
                and (
                    canonical.transaction_count != existing_row.transaction_count
                    or canonical.gross_sales != existing_row.gross_sales
                    or canonical.refunds != existing_row.refunds
                    or canonical.fees != existing_row.fees
                    or canonical.net_amount != existing_row.net_amount
                )
            )
            # Allow a full polled settlement (with balance transactions & fees)
            # to upgrade an earlier unbooked webhook stub (transaction_count == 0).
            can_refresh_settlement_stub = (
                update_unbooked_daily
                and canonical.kind is EventKind.SETTLEMENT
                and existing_row.event_kind == EventKind.SETTLEMENT.value
                and existing_row.status in {"pending", "needs_review"}
                and existing_row.booked_voucher_id is None
                and existing_row.transaction_count == 0
                and canonical.transaction_count > 0
            )
            if not (can_refresh_daily or can_refresh_settlement_stub):
                duplicates += 1
                continue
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
        else:
            row = CommerceEvent(
                company_id=company.id,
                connection_id=connection.id,
                provider=canonical.provider,
                external_event_id=ext_id,
                event_kind=canonical.kind.value,
                event_date=canonical.event_date,
                reference=canonical.reference[:64],
                description=canonical.description[:255],
                currency=canonical.currency[:8],
                gross_sales=canonical.gross_sales,
                refunds=canonical.refunds,
                fees=canonical.fees,
                net_amount=canonical.net_amount,
                transaction_count=canonical.transaction_count,
                canonical_payload=serialize_canonical_event(canonical),
                status="needs_review" if canonical.needs_review else "pending",
                needs_review=canonical.needs_review,
                warnings_json=list(canonical.warnings),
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
        if connection.provider in _DAILY_ORDER_OVERLAP_PROVIDERS:
            same_day_existing = existing_same_day_ids.setdefault(canonical.event_date, set())
            if _is_daily_aggregate_id(connection.provider, ext_id) and any(
                _is_single_order_id(connection.provider, other) for other in same_day_existing
            ):
                overlap_warnings.append(
                    "Det finnes allerede enkeltordrer mottatt via webhook for denne dagen. "
                    "Kontroller før bokføring for å unngå dobbeltføring."
                )
            elif _is_single_order_id(connection.provider, ext_id) and any(
                _is_daily_aggregate_id(connection.provider, other) for other in same_day_existing
            ):
                overlap_warnings.append(
                    "Det finnes allerede et samlet dagssalg for denne dagen. "
                    "Kontroller før bokføring for å unngå dobbeltføring."
                )
            same_day_existing.add(ext_id)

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
                dict.fromkeys([*canonical.warnings, *overlap_warnings, str(err)])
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
        row.needs_review = preview.needs_review or not preview.can_book or bool(overlap_warnings)
        row.status = "needs_review" if row.needs_review else "pending"

        # Never auto-post an in-progress Norwegian calendar day's daily aggregate:
        # freezing today's partial revenue as an immutable voucher would drop later orders.
        is_open_daily_sales = (
            canonical.kind is EventKind.DAILY_SALES and canonical.event_date >= today_oslo
        )
        can_auto = (
            allow_auto_post
            and connection.auto_post
            and preview.can_auto_book
            and not overlap_warnings
            and not is_open_daily_sales
        )
        if can_auto:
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
        elif row.needs_review:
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


async def sync_connection(
    db: AsyncSession,
    *,
    company: Company,
    connection: CommerceConnection,
    since: date | None = None,
    until: date | None = None,
    http_client: httpx.AsyncClient | None = None,
    allow_auto_post: bool = True,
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
    produces_daily_sales = adapter.manifest.default_event_kind is EventKind.DAILY_SALES and not (
        adapter.manifest.slug == "shopify" and cfg.get("sync_mode") == "payouts"
    )
    if until is not None:
        effective_until = until
    elif produces_daily_sales:
        # Automatic daily-sales polling only covers closed Norwegian calendar days
        # so mid-day syncs never freeze an incomplete day's revenue.
        effective_until = today - timedelta(days=1)
    else:
        effective_until = today

    if since is not None:
        effective_since = since
    elif connection.last_synced_at is not None:
        # 2-day overlap catches late-settled payouts/orders; dedupe prevents duplicates.
        effective_since = as_utc(connection.last_synced_at).astimezone(OSLO).date() - timedelta(
            days=2
        )
    else:
        effective_since = effective_until - timedelta(days=30)

    if effective_since > effective_until:
        effective_since = effective_until
    if (effective_until - effective_since).days > _MAX_SYNC_WINDOW_DAYS:
        raise InvalidConnectorConfigError(
            f"synkroniseringsperioden kan være høyst {_MAX_SYNC_WINDOW_DAYS} dager om gangen"
        )

    creds = parse_stored_credentials(connection)
    if connection.auth_mode in {"api_key", "oauth2"} and not creds:
        raise ConnectorAuthError(
            "tilkoblingen mangler lagrede tilgangsnøkler. "
            "Legg inn nøkler på nytt under Tilkoblinger"
        )

    # Release the DB transaction before slow external provider HTTP I/O so an
    # unresponsive merchant store cannot pin a Neon pool connection open.
    await release_db_before_io(db)
    owns_client = http_client is None
    client = http_client or build_connector_http_client()
    try:
        canonical_events = await adapter.fetch_events(
            credentials=creds,
            config=cfg,
            since=effective_since,
            until=effective_until,
            http_client=client,
        )
    except ConnectorAuthError as err:
        connection.last_synced_at = utc_now()
        connection.last_sync_status = "error"
        connection.status = "error"
        connection.last_error_code = "connector_auth"
        connection.last_error_message = str(err)[:255]
        # Commit error state before raising so FastAPI's DbSession exception rollback
        # does not erase the recorded auth failure (same pattern as login lockout).
        await db.commit()
        raise
    except (ConnectorSyncError, InvalidWebhookUrlError, httpx.HTTPError) as err:
        if isinstance(err, httpx.HTTPError):
            safe_error = f"fikk ikke kontakt med {adapter.manifest.name}: {type(err).__name__}"
        elif isinstance(err, InvalidWebhookUrlError):
            safe_error = f"blokkerte usikker adresse hos {adapter.manifest.name}: {err}"
        else:
            safe_error = str(err)
        connection.last_synced_at = utc_now()
        connection.last_sync_status = "error"
        connection.last_error_code = "connector_sync"
        connection.last_error_message = safe_error[:255]
        await db.commit()
        if isinstance(err, (httpx.HTTPError, InvalidWebhookUrlError)):
            raise ConnectorSyncError(safe_error) from err
        raise
    finally:
        if owns_client:
            await client.aclose()

    result = await ingest_canonical_events(
        db,
        company=company,
        connection=connection,
        events=canonical_events,
        update_unbooked_daily=True,
        allow_auto_post=allow_auto_post,
    )
    connection.last_synced_at = utc_now()
    connection.last_sync_status = "ok"
    if connection.status == "error":
        connection.status = "active"
    connection.last_error_code = None
    connection.last_error_message = None
    connection.sync_cursor = effective_until.isoformat()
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
    conn = await db.scalar(
        select(CommerceConnection).where(CommerceConnection.public_id == public_id.strip())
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
    lower_headers = {k.lower(): v for k, v in headers.items()}
    events = adapter.verify_and_parse_webhook(
        headers=lower_headers,
        raw_body=raw_body,
        webhook_secret=conn.webhook_secret_encrypted,
        credentials=parse_stored_credentials(conn),
        config=dict(conn.config_json or {}),
    )
    result = await ingest_canonical_events(db, company=company, connection=conn, events=events)
    conn.last_synced_at = utc_now()
    conn.last_sync_status = "ok"
    if conn.status == "error":
        conn.status = "active"
    conn.last_error_code = None
    conn.last_error_message = None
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

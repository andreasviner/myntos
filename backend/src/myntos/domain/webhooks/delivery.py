"""Outbound webhook HTTP delivery, bounded exponential-backoff retries, and history pruning.

Extracted from :mod:`myntos.domain.webhooks.service` and re-exported there so
all existing callers and test monkeypatches keep working identically.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

import httpx
from fastapi import BackgroundTasks, Request
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.core.clock import as_utc, utc_now
from myntos.core.config import Settings, get_settings
from myntos.core.schedule import seconds_until_aligned_tick
from myntos.domain.ledger.models import Company
from myntos.domain.webhooks.crypto import compute_signature, open_secret
from myntos.domain.webhooks.errors import (
    InvalidWebhookEventsError,
    InvalidWebhookUrlError,
    WebhookNotAvailableError,
    WebhookNotFoundError,
)
from myntos.domain.webhooks.models import WebhookDelivery, WebhookEndpoint
from myntos.domain.webhooks.ssrf import (
    HostResolver,
    build_ssrf_transport,
    validate_webhook_url,
    verify_host_addresses_async,
)

logger = logging.getLogger(__name__)

# Bounded automatic retry policy for transient failures (timeout, network error,
# HTTP 408/429/5xx). Total attempts = 1 initial + up to 3 exponential retries.
WEBHOOK_AUTO_RETRY_MAX_ATTEMPTS: Final[int] = 4
WEBHOOK_RETRY_BACKOFF_SECONDS: Final[tuple[float, ...]] = (1.0, 4.0, 16.0)
_TRANSIENT_ERROR_CODES: Final[frozenset[str]] = frozenset({"timeout", "network_error"})
_TRANSIENT_HTTP_STATUSES: Final[frozenset[int]] = frozenset({408, 429})

# Bounded delivery history retention so webhook_delivery never grows unboundedly.
WEBHOOK_DELIVERY_RETENTION_DAYS: Final[int] = 90
WEBHOOK_MAX_DELIVERIES_PER_ENDPOINT: Final[int] = 500

_QUEUED_SWEEP_MIN_AGE_SECONDS: Final[int] = 30
_QUEUED_SWEEP_BATCH_LIMIT: Final[int] = 100
_QUEUED_SWEEP_FIRST_DELAY_SECONDS: Final[float] = 10.0
_QUEUED_SWEEP_INTERVAL_SECONDS: Final[int] = 1800


def _svc_attr[T](name: str, default: T) -> T:
    """Resolve ``name`` through ``myntos.domain.webhooks.service`` for test monkeypatches."""
    mod = sys.modules.get("myntos.domain.webhooks.service")
    if mod is None:
        return default
    return getattr(mod, name, default)


@dataclass(frozen=True)
class _HttpDeliveryOutcome:
    status: str  # "delivered" | "failed"
    http_status: int | None
    error_code: str | None
    delivered_at: datetime | None


def _is_transient_failure(outcome: _HttpDeliveryOutcome) -> bool:
    """Return True iff ``outcome`` represents a retryable transient delivery failure.

    Permanent refusals (SSRF blocks, redirects, missing secrets, 4xx client
    errors other than 408/429) must never be retried automatically.
    """
    if outcome.status != "failed":
        return False
    if outcome.error_code in _TRANSIENT_ERROR_CODES:
        return True
    if outcome.http_status is None:
        return False
    return outcome.http_status in _TRANSIENT_HTTP_STATUSES or 500 <= outcome.http_status <= 599


async def _send_webhook_http(
    *,
    company_id: int,
    endpoint_id: int,
    delivery_id: int,
    url: str,
    secret_encrypted: bytes,
    event_type: str,
    event_id: str,
    payload_json: str,
    instant: datetime,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: HostResolver | None = None,
    settings: Settings | None = None,
) -> _HttpDeliveryOutcome:
    """Perform SSRF validation, HMAC signing, and HTTP POST with no DB session held."""
    cfg = settings or get_settings()
    timestamp = int(instant.timestamp())
    verify_host_fn = _svc_attr("verify_host_addresses_async", verify_host_addresses_async)

    try:
        validate_webhook_url(url, allow_insecure=cfg.webhook_allow_insecure_urls)
        if resolver is not None and transport is not None:
            await verify_host_fn(
                url,
                allow_insecure=cfg.webhook_allow_insecure_urls,
                resolver=resolver,
            )
    except InvalidWebhookUrlError:
        logger.warning(
            "Blocked outbound webhook delivery %d for company %d endpoint %d: ssrf_blocked",
            delivery_id,
            company_id,
            endpoint_id,
        )
        return _HttpDeliveryOutcome("failed", None, "ssrf_blocked", None)

    try:
        raw_secret = open_secret(secret_encrypted, settings=cfg)
    except WebhookNotAvailableError:
        logger.warning(
            "Outbound webhook delivery %d for company %d endpoint %d failed: secret_unavailable",
            delivery_id,
            company_id,
            endpoint_id,
        )
        return _HttpDeliveryOutcome("failed", None, "secret_unavailable", None)

    signature = compute_signature(raw_secret, timestamp, payload_json)
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": "Myntos-Webhooks/1.0",
        "X-Myntos-Event": event_type,
        "X-Myntos-Delivery": event_id,
        "X-Myntos-Timestamp": str(timestamp),
        "X-Myntos-Signature": signature,
    }

    effective_transport = (
        transport
        if transport is not None
        else build_ssrf_transport(
            allow_insecure=cfg.webhook_allow_insecure_urls,
            resolver=resolver,
        )
    )
    try:
        async with (
            httpx.AsyncClient(
                timeout=cfg.webhook_timeout_seconds,
                follow_redirects=False,
                transport=effective_transport,
                trust_env=False,
            ) as client,
            # Stream and inspect only the status line without buffering the
            # remote response body (prevents OOM DoS from multi-GB receivers).
            client.stream(
                "POST",
                url,
                content=payload_json.encode("utf-8"),
                headers=headers,
            ) as response,
        ):
            status_code = response.status_code
    except (InvalidWebhookUrlError, httpx.InvalidURL):
        logger.warning(
            "Blocked outbound webhook delivery %d for company %d endpoint %d: ssrf_blocked",
            delivery_id,
            company_id,
            endpoint_id,
        )
        return _HttpDeliveryOutcome("failed", None, "ssrf_blocked", None)
    except httpx.TimeoutException:
        logger.warning(
            "Outbound webhook delivery %d for company %d endpoint %d timed out",
            delivery_id,
            company_id,
            endpoint_id,
        )
        return _HttpDeliveryOutcome("failed", None, "timeout", None)
    except httpx.RequestError as error:
        logger.warning(
            "Outbound webhook delivery %d for company %d endpoint %d network error: %s",
            delivery_id,
            company_id,
            endpoint_id,
            type(error).__name__,
        )
        return _HttpDeliveryOutcome("failed", None, "network_error", None)

    if 200 <= status_code < 300:
        return _HttpDeliveryOutcome("delivered", status_code, None, instant)
    if 300 <= status_code < 400:
        logger.warning(
            "Outbound webhook delivery %d for company %d endpoint %d rejected redirect HTTP %d",
            delivery_id,
            company_id,
            endpoint_id,
            status_code,
        )
        return _HttpDeliveryOutcome("failed", status_code, "redirect_rejected", None)
    logger.warning(
        "Outbound webhook delivery %d for company %d endpoint %d failed with HTTP %d",
        delivery_id,
        company_id,
        endpoint_id,
        status_code,
    )
    return _HttpDeliveryOutcome("failed", status_code, f"http_{status_code}", None)


async def deliver_record(
    db: AsyncSession,
    *,
    endpoint: WebhookEndpoint,
    delivery: WebhookDelivery,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: HostResolver | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> WebhookDelivery:
    """Sign and send one ``WebhookDelivery`` over HTTP POST with SSRF verification.

    Redirects are disabled (``follow_redirects=False``) so a remote 3xx response
    cannot bounce the request onto an internal IP address. In tests, pass an
    injected ``transport`` (and optional ``resolver``) so zero live network
    calls occur.
    """
    instant = as_utc(now or utc_now())
    delivery.attempts += 1

    outcome = await _send_webhook_http(
        company_id=delivery.company_id,
        endpoint_id=endpoint.id,
        delivery_id=delivery.id,
        url=endpoint.url,
        secret_encrypted=endpoint.secret_encrypted,
        event_type=delivery.event_type,
        event_id=delivery.event_id,
        payload_json=delivery.payload_json,
        instant=instant,
        transport=transport,
        resolver=resolver,
        settings=settings,
    )
    delivery.status = outcome.status
    delivery.http_status = outcome.http_status
    delivery.error_code = outcome.error_code
    if outcome.delivered_at is not None:
        delivery.delivered_at = outcome.delivered_at
    await db.flush()
    return delivery


async def dispatch_event(
    db: AsyncSession,
    *,
    company_id: int,
    event_type: str,
    resource_type: str,
    resource_id: int | str,
    data: dict[str, Any] | None = None,
    deliver_now: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: HostResolver | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> list[WebhookDelivery]:
    """Record (and optionally deliver) a business event to all matching active endpoints.

    Only endpoints belonging to ``company_id`` with ``active=True`` and
    ``event_type`` in their subscribed ``events`` list receive a delivery row.
    """
    from myntos.domain.webhooks import service as webhooks_service

    if event_type not in webhooks_service.WEBHOOK_EVENT_SET:
        raise InvalidWebhookEventsError(f"ukjent webhook-hendelse: {event_type}")

    endpoints = list(
        await db.scalars(
            select(WebhookEndpoint)
            .where(
                WebhookEndpoint.company_id == company_id,
                WebhookEndpoint.active.is_(True),
            )
            .order_by(WebhookEndpoint.id)
        )
    )
    matching = [ep for ep in endpoints if event_type in (ep.events or [])]
    if not matching:
        return []

    instant = as_utc(now or utc_now())
    deliveries: list[WebhookDelivery] = []
    for endpoint in matching:
        event_id, payload_json = webhooks_service.build_event_payload(
            company_id=company_id,
            event_type=event_type,
            resource_type=resource_type,
            resource_id=resource_id,
            occurred_at=instant,
            data=data,
        )
        delivery = WebhookDelivery(
            company_id=company_id,
            endpoint_id=endpoint.id,
            event_type=event_type,
            event_id=event_id,
            payload_json=payload_json,
            status="queued",
            attempts=0,
            created_at=instant,
        )
        db.add(delivery)
        await db.flush()
        if deliver_now:
            await deliver_record(
                db,
                endpoint=endpoint,
                delivery=delivery,
                transport=transport,
                resolver=resolver,
                settings=settings,
                now=instant,
            )
        deliveries.append(delivery)
    return deliveries


async def send_test_ping(
    db: AsyncSession,
    *,
    company: Company,
    webhook_id: int,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: HostResolver | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> WebhookDelivery:
    """Send a signed ``webhook.test`` ping to one company-owned endpoint and record the outcome."""
    from myntos.domain.webhooks import service as webhooks_service

    endpoint = await webhooks_service.get_endpoint(db, company=company, webhook_id=webhook_id)
    instant = as_utc(now or utc_now())
    event_id, payload_json = webhooks_service.build_event_payload(
        company_id=company.id,
        event_type=webhooks_service.WEBHOOK_TEST_EVENT,
        resource_type="webhook_endpoint",
        resource_id=endpoint.id,
        occurred_at=instant,
    )
    delivery = WebhookDelivery(
        company_id=company.id,
        endpoint_id=endpoint.id,
        event_type=webhooks_service.WEBHOOK_TEST_EVENT,
        event_id=event_id,
        payload_json=payload_json,
        status="queued",
        attempts=0,
        created_at=instant,
    )
    db.add(delivery)
    await db.flush()
    return await deliver_record(
        db,
        endpoint=endpoint,
        delivery=delivery,
        transport=transport,
        resolver=resolver,
        settings=settings,
        now=instant,
    )


async def retry_delivery(
    db: AsyncSession,
    *,
    company: Company,
    webhook_id: int,
    delivery_id: int,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: HostResolver | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> WebhookDelivery:
    """Re-send one existing delivery record for ``company``'s webhook endpoint."""
    from myntos.domain.webhooks import service as webhooks_service

    endpoint = await webhooks_service.get_endpoint(db, company=company, webhook_id=webhook_id)
    delivery = await db.scalar(
        select(WebhookDelivery).where(
            WebhookDelivery.id == delivery_id,
            WebhookDelivery.endpoint_id == endpoint.id,
            WebhookDelivery.company_id == company.id,
        )
    )
    if delivery is None:
        raise WebhookNotFoundError("finner ikke webhook-leveringen")
    return await deliver_record(
        db,
        endpoint=endpoint,
        delivery=delivery,
        transport=transport,
        resolver=resolver,
        settings=settings,
        now=now,
    )


async def deliver_queued_by_ids(
    sessions: async_sessionmaker[AsyncSession],
    delivery_ids: Sequence[int],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    max_attempts: int = WEBHOOK_AUTO_RETRY_MAX_ATTEMPTS,
    backoff_delays: Sequence[float] | None = None,
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Deliver queued ``WebhookDelivery`` rows in the background after commit.

    Each attempt loads metadata in a short session, executes the outbound HTTP
    POST with **no** database connection or transaction held, and records the
    outcome in a second short session. Transient failures (timeouts, network
    errors, HTTP 408/429/5xx) are automatically retried up to ``max_attempts``
    total attempts with exponential backoff; permanent failures (SSRF blocks,
    redirects, other 4xx) stop immediately. While retries remain, the row stays
    ``queued`` so a process restart can still resume the remaining attempts via
    :func:`sweep_queued_deliveries` without ever exceeding ``max_attempts``.
    """
    if not delivery_ids:
        return
    bounded_max = max(1, max_attempts)
    delays = WEBHOOK_RETRY_BACKOFF_SECONDS if backoff_delays is None else backoff_delays
    for delivery_id in delivery_ids:
        try:
            while True:
                async with sessions() as db:
                    delivery = await db.get(WebhookDelivery, delivery_id)
                    if delivery is None or delivery.status == "delivered":
                        break
                    endpoint = await db.get(WebhookEndpoint, delivery.endpoint_id)
                    if (
                        endpoint is None
                        or not endpoint.active
                        or endpoint.company_id != delivery.company_id
                    ):
                        delivery.status = "failed"
                        delivery.error_code = "endpoint_inactive"
                        await db.commit()
                        break
                    if delivery.attempts >= bounded_max:
                        if delivery.status == "queued":
                            delivery.status = "failed"
                            await db.commit()
                        break
                    snap_company_id = delivery.company_id
                    snap_endpoint_id = endpoint.id
                    snap_url = endpoint.url
                    snap_secret = endpoint.secret_encrypted
                    snap_event_type = delivery.event_type
                    snap_event_id = delivery.event_id
                    snap_payload = delivery.payload_json

                instant = utc_now()
                outcome = await _send_webhook_http(
                    company_id=snap_company_id,
                    endpoint_id=snap_endpoint_id,
                    delivery_id=delivery_id,
                    url=snap_url,
                    secret_encrypted=snap_secret,
                    event_type=snap_event_type,
                    event_id=snap_event_id,
                    payload_json=snap_payload,
                    instant=instant,
                    transport=transport,
                )

                will_retry = False
                retry_index = 0
                async with sessions() as db:
                    row = await db.get(WebhookDelivery, delivery_id)
                    if row is None or row.status == "delivered":
                        break
                    row.attempts += 1
                    retry_index = row.attempts - 1
                    will_retry = _is_transient_failure(outcome) and row.attempts < bounded_max
                    row.status = "queued" if will_retry else outcome.status
                    row.http_status = outcome.http_status
                    row.error_code = outcome.error_code
                    if outcome.delivered_at is not None:
                        row.delivered_at = outcome.delivered_at
                    await db.commit()

                if not will_retry:
                    break
                if delays:
                    delay = delays[min(retry_index, len(delays) - 1)]
                    if delay > 0:
                        await sleep_fn(delay)
        except Exception:
            logger.exception("Background webhook delivery failed for delivery %d", delivery_id)


async def prune_old_deliveries(
    db: AsyncSession,
    *,
    retention_days: int = WEBHOOK_DELIVERY_RETENTION_DAYS,
    max_per_endpoint: int = WEBHOOK_MAX_DELIVERIES_PER_ENDPOINT,
    now: datetime | None = None,
) -> int:
    """Trim old finalized webhook delivery history by age and per-endpoint cap.

    Deletes finalized (``status != 'queued'``) rows older than
    ``retention_days`` (default 90 days), and trims any endpoint with more than
    ``max_per_endpoint`` (default 500) remaining deliveries down to its newest
    ``max_per_endpoint`` rows so ``webhook_delivery`` cannot grow unboundedly.
    """
    deleted = 0
    cutoff = as_utc(now or utc_now()) - timedelta(days=max(1, retention_days))
    age_result = await db.execute(
        delete(WebhookDelivery).where(
            WebhookDelivery.status != "queued",
            WebhookDelivery.created_at < cutoff,
        )
    )
    deleted += int(age_result.rowcount or 0)  # type: ignore[attr-defined]

    if max_per_endpoint > 0:
        over_cap_endpoints = list(
            await db.scalars(
                select(WebhookDelivery.endpoint_id)
                .group_by(WebhookDelivery.endpoint_id)
                .having(func.count(WebhookDelivery.id) > max_per_endpoint)
            )
        )
        for endpoint_id in over_cap_endpoints:
            overflow_ids = list(
                await db.scalars(
                    select(WebhookDelivery.id)
                    .where(WebhookDelivery.endpoint_id == endpoint_id)
                    .order_by(WebhookDelivery.created_at.desc(), WebhookDelivery.id.desc())
                    .offset(max_per_endpoint)
                )
            )
            if not overflow_ids:
                continue
            cap_result = await db.execute(
                delete(WebhookDelivery).where(
                    WebhookDelivery.id.in_(overflow_ids),
                    WebhookDelivery.status != "queued",
                )
            )
            deleted += int(cap_result.rowcount or 0)  # type: ignore[attr-defined]
    return deleted


async def schedule_event(
    db: AsyncSession,
    request: Request,
    background: BackgroundTasks,
    *,
    company_id: int,
    event_type: str,
    resource_type: str,
    resource_id: int | str,
    data: dict[str, Any] | None = None,
) -> list[int]:
    """Queue a business event inside the current transaction and dispatch after commit.

    Zero background work runs when the company has no active webhook subscribed
    to ``event_type``. If the enclosing request rolls back, the queued rows roll
    back with it and ``BackgroundTasks`` never executes.
    """
    dispatch_fn = _svc_attr("dispatch_event", dispatch_event)
    deliver_fn = _svc_attr("deliver_queued_by_ids", deliver_queued_by_ids)
    deliveries = await dispatch_fn(
        db,
        company_id=company_id,
        event_type=event_type,
        resource_type=resource_type,
        resource_id=resource_id,
        data=data,
        deliver_now=False,
    )
    if not deliveries:
        return []
    # Commit before returning so BackgroundTasks (which runs before FastAPI's
    # yield-dependency teardown commits get_session) and any fast webhook
    # receiver calling back into the API immediately see both the business
    # resource and the queued delivery rows.
    await db.commit()
    delivery_ids = [item.id for item in deliveries]
    # Lazy imports avoid circular dependency between domain and api.v1 modules.
    from myntos.api.v1.saft_innlesing import get_import_sessions
    from myntos.api.v1.webhooks import get_webhook_transport

    sessions_provider = request.app.dependency_overrides.get(
        get_import_sessions, get_import_sessions
    )
    transport_provider = request.app.dependency_overrides.get(
        get_webhook_transport, get_webhook_transport
    )
    background.add_task(
        deliver_fn,
        sessions_provider(),
        delivery_ids,
        transport=transport_provider(),
    )
    return delivery_ids


async def sweep_queued_deliveries(
    sessions: async_sessionmaker[AsyncSession],
    *,
    min_age_seconds: int = _QUEUED_SWEEP_MIN_AGE_SECONDS,
    limit: int = _QUEUED_SWEEP_BATCH_LIMIT,
    transport: httpx.AsyncBaseTransport | None = None,
    now: datetime | None = None,
    max_attempts: int = WEBHOOK_AUTO_RETRY_MAX_ATTEMPTS,
    backoff_delays: Sequence[float] = WEBHOOK_RETRY_BACKOFF_SECONDS,
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> int:
    """Pick up ``WebhookDelivery`` rows stranded in ``queued`` across a restart.

    Ignores rows younger than ``min_age_seconds`` so in-flight FastAPI
    ``BackgroundTasks`` deliveries are not double-sent.
    """
    cutoff = as_utc(now or utc_now()) - timedelta(seconds=max(0, min_age_seconds))
    async with sessions() as db:
        delivery_ids = list(
            await db.scalars(
                select(WebhookDelivery.id)
                .where(
                    WebhookDelivery.status == "queued",
                    WebhookDelivery.created_at <= cutoff,
                )
                .order_by(WebhookDelivery.created_at.asc(), WebhookDelivery.id.asc())
                .limit(max(1, limit))
            )
        )
    if not delivery_ids:
        return 0
    deliver_fn = _svc_attr("deliver_queued_by_ids", deliver_queued_by_ids)
    await deliver_fn(
        sessions,
        delivery_ids,
        transport=transport,
        max_attempts=max_attempts,
        backoff_delays=backoff_delays,
        sleep_fn=sleep_fn,
    )
    return len(delivery_ids)


async def sweep_regularly(
    sessions: async_sessionmaker[AsyncSession],
    *,
    first_delay_seconds: float = _QUEUED_SWEEP_FIRST_DELAY_SECONDS,
    interval_seconds: int = _QUEUED_SWEEP_INTERVAL_SECONDS,
) -> None:
    """Recover stranded queued webhooks and trim old delivery history on 30-minute ticks."""
    await asyncio.sleep(first_delay_seconds)
    while True:
        try:
            sweep_fn = _svc_attr("sweep_queued_deliveries", sweep_queued_deliveries)
            swept = await sweep_fn(sessions)
            if swept:
                logger.info("Recovered %d stranded queued webhook deliveries", swept)
            async with sessions() as db:
                prune_fn = _svc_attr("prune_old_deliveries", prune_old_deliveries)
                pruned = await prune_fn(db)
                if pruned:
                    await db.commit()
                    logger.info("Pruned %d expired/overflow webhook delivery rows", pruned)
        except Exception:
            logger.exception("Webhook queued-delivery sweep failed")
        await asyncio.sleep(seconds_until_aligned_tick(interval_seconds))

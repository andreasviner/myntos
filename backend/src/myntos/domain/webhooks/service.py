"""Outbound webhook management, Fernet secret sealing, HMAC-SHA256 signing, and dispatch.

Signing secrets are generated with 256 bits of entropy (``whsec_...``), sealed
at rest with Fernet under ``WEBHOOK_ENCRYPTION_KEY`` (falling back to
``TOTP_ENCRYPTION_KEY`` and ``GOVERNMENT_TOKEN_KEY``; fail-closed if none is
configured), and returned in plaintext **once** at creation or rotation.

Outbound payloads carry strictly non-PII event metadata (``event_id``,
``event_type``, ``company_id``, ``occurred_at``, ``resource_type``,
``resource_id``) so accounting prose, party names, and amounts never leave
Myntos in webhook bodies: a receiver that needs details fetches the record
through the authenticated API.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final

import httpx
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import as_utc, utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.identity.models import User
from myntos.domain.ledger.models import Company
from myntos.domain.webhooks.errors import (
    InvalidWebhookDataError,
    InvalidWebhookEventsError,
    InvalidWebhookUrlError,
    WebhookNotAvailableError,
    WebhookNotFoundError,
)
from myntos.domain.webhooks.models import WebhookDelivery, WebhookEndpoint
from myntos.domain.webhooks.ssrf import HostResolver, validate_webhook_url, verify_host_addresses

logger = logging.getLogger(__name__)

# Closed set of subscribable business events.
WEBHOOK_EVENTS: tuple[str, ...] = (
    "faktura.utstedt",
    "faktura.betalt",
    "bilag.bokfort",
    "innkommende.mottatt",
    "periodelas.endret",
)
WEBHOOK_EVENT_SET: frozenset[str] = frozenset(WEBHOOK_EVENTS)

# Synthetic event type sent only by ``POST .../webhooks/{webhook_id}/test``.
WEBHOOK_TEST_EVENT = "webhook.test"

WEBHOOK_SECRET_PREFIX = "whsec_"  # noqa: S105 - public format prefix, not a credential
SECRET_DISPLAY_PREFIX_LENGTH = 10
MAX_ENDPOINTS_PER_COMPANY = 20
MAX_NAME_LENGTH = 120
DEFAULT_DELIVERY_LIMIT = 50
MAX_DELIVERY_LIMIT = 200


class _Unset:
    pass


UNSET: Final[_Unset] = _Unset()


@dataclass(frozen=True)
class CreatedWebhookEndpoint:
    """Result of creating a webhook endpoint or rotating its signing secret."""

    endpoint: WebhookEndpoint
    # Plaintext ``whsec_...`` secret shown once; never persisted unencrypted.
    signing_secret: str


@dataclass(frozen=True)
class EndpointWithLastDelivery:
    """An endpoint paired with summary info about its most recent delivery attempt."""

    endpoint: WebhookEndpoint
    last_delivery_status: str | None
    last_delivery_at: datetime | None


# --- Encryption & Signing ------------------------------------------------------------


def _cipher(settings: Settings | None = None) -> Fernet:
    cfg = settings or get_settings()
    key = (
        cfg.webhook_encryption_key.strip()
        or cfg.totp_encryption_key.strip()
        or cfg.government_token_key.strip()
    )
    if not key:
        raise WebhookNotAvailableError(
            "utgående webhooks er ikke slått på i denne installasjonen "
            "(WEBHOOK_ENCRYPTION_KEY mangler)"
        )
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, TypeError, UnicodeEncodeError) as error:
        raise WebhookNotAvailableError(
            "krypteringsnøkkelen for webhooks er feilkonfigurert i denne installasjonen"
        ) from error


def is_webhooks_configured(settings: Settings | None = None) -> bool:
    """Whether a valid Fernet key is available to seal webhook signing secrets."""
    try:
        _cipher(settings)
    except WebhookNotAvailableError:
        return False
    return True


def generate_signing_secret() -> str:
    """Generate a fresh 256-bit webhook signing secret prefixed with ``whsec_``."""
    return f"{WEBHOOK_SECRET_PREFIX}{secrets.token_urlsafe(32)}"


def seal_secret(raw_secret: str, *, settings: Settings | None = None) -> bytes:
    """Encrypt a plaintext signing secret for storage in ``webhook_endpoint``."""
    return _cipher(settings).encrypt(raw_secret.encode("utf-8"))


def open_secret(blob: bytes, *, settings: Settings | None = None) -> str:
    """Decrypt a stored signing secret; fail closed if tampered or key changed."""
    try:
        return _cipher(settings).decrypt(blob).decode("utf-8")
    except (InvalidToken, UnicodeDecodeError) as error:
        raise WebhookNotAvailableError(
            "kunne ikke dekryptere signeringshemmeligheten for webhook-endepunktet. "
            "Roter hemmeligheten eller kontakt den som drifter installasjonen"
        ) from error


def compute_signature(secret: str, timestamp: int, body: str | bytes) -> str:
    """Compute ``sha256=<hex HMAC-SHA256>`` over ``"{timestamp}.{body}"``."""
    body_text = body.decode("utf-8") if isinstance(body, bytes) else body
    signed_payload = f"{timestamp}.{body_text}".encode()
    digest = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_signature(secret: str, timestamp: int, body: str | bytes, signature: str) -> bool:
    """Constant-time verification of an ``X-Myntos-Signature`` header value."""
    expected = compute_signature(secret, timestamp, body)
    return hmac.compare_digest(expected, signature)


# --- Validation helpers --------------------------------------------------------------


def _validate_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not cleaned:
        raise InvalidWebhookDataError("webhook-endepunktet må ha et navn")
    if len(cleaned) > MAX_NAME_LENGTH:
        raise InvalidWebhookDataError(f"navnet kan ha høyst {MAX_NAME_LENGTH} tegn")
    return cleaned


def validate_events(events: Sequence[str]) -> list[str]:
    """Validate and deduplicate subscribed events against the closed event set."""
    if not events:
        raise InvalidWebhookEventsError("velg minst en hendelse som webhooken skal motta")
    cleaned = [item.strip() for item in events]
    unknown = sorted({item for item in cleaned if item not in WEBHOOK_EVENT_SET})
    if unknown:
        allowed = ", ".join(WEBHOOK_EVENTS)
        raise InvalidWebhookEventsError(
            f"ukjent webhook-hendelse: {', '.join(unknown)}. Gyldige hendelser er: {allowed}"
        )
    chosen = set(cleaned)
    # Canonical ordering keeps stored JSON stable across updates.
    return [event for event in WEBHOOK_EVENTS if event in chosen]


def build_event_payload(
    *,
    company_id: int,
    event_type: str,
    resource_type: str,
    resource_id: int | str,
    event_id: str | None = None,
    occurred_at: datetime | None = None,
) -> tuple[str, str]:
    """Build ``(event_id, canonical_json)`` containing strictly non-PII event metadata."""
    resolved_id = event_id or str(uuid.uuid4())
    timestamp = as_utc(occurred_at or utc_now()).isoformat()
    payload = {
        "company_id": company_id,
        "event_id": resolved_id,
        "event_type": event_type,
        "occurred_at": timestamp,
        "resource_id": str(resource_id),
        "resource_type": resource_type,
    }
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    return resolved_id, body


# --- CRUD ----------------------------------------------------------------------------


async def get_endpoint(db: AsyncSession, *, company: Company, webhook_id: int) -> WebhookEndpoint:
    """One webhook endpoint belonging to ``company``; another company's is 404."""
    endpoint = await db.scalar(
        select(WebhookEndpoint).where(
            WebhookEndpoint.id == webhook_id,
            WebhookEndpoint.company_id == company.id,
        )
    )
    if endpoint is None:
        raise WebhookNotFoundError("finner ikke webhook-endepunktet")
    return endpoint


async def list_endpoints(db: AsyncSession, *, company: Company) -> list[EndpointWithLastDelivery]:
    """List all webhook endpoints for ``company`` with latest delivery status."""
    endpoints = list(
        await db.scalars(
            select(WebhookEndpoint)
            .where(WebhookEndpoint.company_id == company.id)
            .order_by(WebhookEndpoint.active.desc(), WebhookEndpoint.id.desc())
        )
    )
    if not endpoints:
        return []

    endpoint_ids = [ep.id for ep in endpoints]
    # Fetch latest delivery id per endpoint in one query.
    latest_subq = (
        select(
            WebhookDelivery.endpoint_id,
            func.max(WebhookDelivery.id).label("max_id"),
        )
        .where(
            WebhookDelivery.company_id == company.id,
            WebhookDelivery.endpoint_id.in_(endpoint_ids),
        )
        .group_by(WebhookDelivery.endpoint_id)
        .subquery()
    )
    latest_rows = list(
        await db.scalars(
            select(WebhookDelivery).join(latest_subq, WebhookDelivery.id == latest_subq.c.max_id)
        )
    )
    latest_by_endpoint = {row.endpoint_id: row for row in latest_rows}

    result: list[EndpointWithLastDelivery] = []
    for ep in endpoints:
        latest = latest_by_endpoint.get(ep.id)
        result.append(
            EndpointWithLastDelivery(
                endpoint=ep,
                last_delivery_status=latest.status if latest is not None else None,
                last_delivery_at=as_utc(latest.delivered_at or latest.created_at)
                if latest is not None
                else None,
            )
        )
    return result


async def create_endpoint(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    name: str,
    url: str,
    events: Sequence[str],
    active: bool = True,
    settings: Settings | None = None,
) -> CreatedWebhookEndpoint:
    """Register a new HTTPS webhook endpoint and return its one-time signing secret."""
    cfg = settings or get_settings()
    cleaned_name = _validate_name(name)
    cleaned_url = validate_webhook_url(url, allow_insecure=cfg.webhook_allow_insecure_urls)
    cleaned_events = validate_events(events)

    existing_count = await db.scalar(
        select(func.count())
        .select_from(WebhookEndpoint)
        .where(WebhookEndpoint.company_id == company.id)
    )
    if (existing_count or 0) >= MAX_ENDPOINTS_PER_COMPANY:
        raise InvalidWebhookDataError(
            f"selskapet kan ha høyst {MAX_ENDPOINTS_PER_COMPANY} webhook-endepunkter"
        )

    raw_secret = generate_signing_secret()
    sealed = seal_secret(raw_secret, settings=cfg)

    endpoint = WebhookEndpoint(
        company_id=company.id,
        name=cleaned_name,
        url=cleaned_url,
        events=cleaned_events,
        secret_encrypted=sealed,
        secret_prefix=raw_secret[:SECRET_DISPLAY_PREFIX_LENGTH],
        active=active,
        created_by_user_id=user.id,
    )
    db.add(endpoint)
    await db.flush()
    return CreatedWebhookEndpoint(endpoint=endpoint, signing_secret=raw_secret)


async def update_endpoint(
    db: AsyncSession,
    *,
    company: Company,
    webhook_id: int,
    name: str | _Unset = UNSET,
    url: str | _Unset = UNSET,
    events: Sequence[str] | _Unset = UNSET,
    active: bool | _Unset = UNSET,
    settings: Settings | None = None,
) -> WebhookEndpoint:
    """Update a webhook endpoint's name, URL, subscribed events, or active flag."""
    cfg = settings or get_settings()
    endpoint = await get_endpoint(db, company=company, webhook_id=webhook_id)

    if not isinstance(name, _Unset):
        endpoint.name = _validate_name(name)
    if not isinstance(url, _Unset):
        endpoint.url = validate_webhook_url(url, allow_insecure=cfg.webhook_allow_insecure_urls)
    if not isinstance(events, _Unset):
        endpoint.events = validate_events(events)
    if not isinstance(active, _Unset):
        endpoint.active = active

    await db.flush()
    return endpoint


async def delete_endpoint(db: AsyncSession, *, company: Company, webhook_id: int) -> None:
    """Permanently delete a webhook endpoint and its delivery history."""
    endpoint = await get_endpoint(db, company=company, webhook_id=webhook_id)
    await db.delete(endpoint)
    await db.flush()


async def rotate_secret(
    db: AsyncSession,
    *,
    company: Company,
    webhook_id: int,
    settings: Settings | None = None,
) -> CreatedWebhookEndpoint:
    """Generate and seal a new signing secret, returning the new secret once."""
    cfg = settings or get_settings()
    endpoint = await get_endpoint(db, company=company, webhook_id=webhook_id)
    raw_secret = generate_signing_secret()
    endpoint.secret_encrypted = seal_secret(raw_secret, settings=cfg)
    endpoint.secret_prefix = raw_secret[:SECRET_DISPLAY_PREFIX_LENGTH]
    endpoint.rotated_at = utc_now()
    await db.flush()
    return CreatedWebhookEndpoint(endpoint=endpoint, signing_secret=raw_secret)


async def list_deliveries(
    db: AsyncSession,
    *,
    company: Company,
    webhook_id: int,
    limit: int = DEFAULT_DELIVERY_LIMIT,
) -> list[WebhookDelivery]:
    """List recent deliveries for one company-owned endpoint, newest first."""
    endpoint = await get_endpoint(db, company=company, webhook_id=webhook_id)
    bounded = max(1, min(limit, MAX_DELIVERY_LIMIT))
    rows = await db.scalars(
        select(WebhookDelivery)
        .where(
            WebhookDelivery.company_id == company.id,
            WebhookDelivery.endpoint_id == endpoint.id,
        )
        .order_by(WebhookDelivery.id.desc())
        .limit(bounded)
    )
    return list(rows)


# --- Delivery & Dispatch -------------------------------------------------------------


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
    cfg = settings or get_settings()
    instant = as_utc(now or utc_now())
    timestamp = int(instant.timestamp())

    delivery.attempts += 1

    # Re-validate URL and (when opening a real network connection or testing DNS
    # rebinding via an injected resolver) verify resolved IPs before sending.
    try:
        validate_webhook_url(endpoint.url, allow_insecure=cfg.webhook_allow_insecure_urls)
        if resolver is not None or transport is None:
            verify_host_addresses(
                endpoint.url,
                allow_insecure=cfg.webhook_allow_insecure_urls,
                resolver=resolver,
            )
    except InvalidWebhookUrlError:
        delivery.status = "failed"
        delivery.http_status = None
        delivery.error_code = "ssrf_blocked"
        await db.flush()
        logger.warning(
            "Blocked outbound webhook delivery %d for endpoint %d: ssrf_blocked",
            delivery.id,
            endpoint.id,
        )
        return delivery

    raw_secret = open_secret(endpoint.secret_encrypted, settings=cfg)
    signature = compute_signature(raw_secret, timestamp, delivery.payload_json)
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": "Myntos-Webhooks/1.0",
        "X-Myntos-Event": delivery.event_type,
        "X-Myntos-Delivery": delivery.event_id,
        "X-Myntos-Timestamp": str(timestamp),
        "X-Myntos-Signature": signature,
    }

    try:
        async with httpx.AsyncClient(
            timeout=cfg.webhook_timeout_seconds,
            follow_redirects=False,
            transport=transport,
        ) as client:
            response = await client.post(
                endpoint.url,
                content=delivery.payload_json.encode("utf-8"),
                headers=headers,
            )
    except httpx.TimeoutException:
        delivery.status = "failed"
        delivery.http_status = None
        delivery.error_code = "timeout"
        await db.flush()
        return delivery
    except httpx.RequestError:
        delivery.status = "failed"
        delivery.http_status = None
        delivery.error_code = "network_error"
        await db.flush()
        return delivery

    delivery.http_status = response.status_code
    if 200 <= response.status_code < 300:
        delivery.status = "delivered"
        delivery.error_code = None
        delivery.delivered_at = instant
    elif 300 <= response.status_code < 400:
        delivery.status = "failed"
        delivery.error_code = "redirect_rejected"
    else:
        delivery.status = "failed"
        delivery.error_code = f"http_{response.status_code}"

    await db.flush()
    return delivery


async def dispatch_event(
    db: AsyncSession,
    *,
    company_id: int,
    event_type: str,
    resource_type: str,
    resource_id: int | str,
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
    if event_type not in WEBHOOK_EVENT_SET:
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
        event_id, payload_json = build_event_payload(
            company_id=company_id,
            event_type=event_type,
            resource_type=resource_type,
            resource_id=resource_id,
            occurred_at=instant,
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
    endpoint = await get_endpoint(db, company=company, webhook_id=webhook_id)
    instant = as_utc(now or utc_now())
    event_id, payload_json = build_event_payload(
        company_id=company.id,
        event_type=WEBHOOK_TEST_EVENT,
        resource_type="webhook_endpoint",
        resource_id=endpoint.id,
        occurred_at=instant,
    )
    delivery = WebhookDelivery(
        company_id=company.id,
        endpoint_id=endpoint.id,
        event_type=WEBHOOK_TEST_EVENT,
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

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
from typing import Any, Final

import httpx
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from fastapi import BackgroundTasks, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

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
from myntos.domain.webhooks.ssrf import (
    HostResolver,
    build_ssrf_transport,
    validate_webhook_url,
    verify_host_addresses_async,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WebhookEventSpec:
    """Machine-readable description of one subscribable outbound webhook event."""

    event_type: str
    resource_type: str
    description: str
    fetch_path: str


# Closed set of subscribable business events (canonical order).
WEBHOOK_EVENT_CATALOG: tuple[WebhookEventSpec, ...] = (
    WebhookEventSpec(
        event_type="faktura.utstedt",
        resource_type="sales_document",
        description="Sales invoice issued, numbered, posted, and archived.",
        fetch_path="/api/v1/companies/{company_id}/faktura/{resource_id}",
    ),
    WebhookEventSpec(
        event_type="faktura.betalt",
        resource_type="sales_document",
        description="Customer payment booked against an issued sales invoice.",
        fetch_path="/api/v1/companies/{company_id}/faktura/{resource_id}",
    ),
    WebhookEventSpec(
        event_type="faktura.kreditert",
        resource_type="sales_document",
        description="Full or partial credit note (kreditnota) issued against a sales invoice.",
        fetch_path="/api/v1/companies/{company_id}/faktura/{resource_id}",
    ),
    WebhookEventSpec(
        event_type="faktura.sendt",
        resource_type="sales_document",
        description="Issued sales invoice sent electronically as EHF over Peppol.",
        fetch_path="/api/v1/companies/{company_id}/faktura/{resource_id}",
    ),
    WebhookEventSpec(
        event_type="bilag.bokfort",
        resource_type="voucher",
        description=(
            "New posted voucher created in the ledger "
            "(payment, composite payment, or manual journal entry)."
        ),
        fetch_path="/api/v1/companies/{company_id}/bilag/{resource_id}",
    ),
    WebhookEventSpec(
        event_type="leverandorfaktura.bokfort",
        resource_type="supplier_invoice",
        description="Supplier invoice or credit note posted onto accounts payable (2400).",
        fetch_path="/api/v1/companies/{company_id}/leverandorfakturaer/{resource_id}",
    ),
    WebhookEventSpec(
        event_type="leverandorfaktura.betalt",
        resource_type="supplier_invoice",
        description="Full or partial payment booked against a supplier invoice.",
        fetch_path="/api/v1/companies/{company_id}/leverandorfakturaer/{resource_id}",
    ),
    WebhookEventSpec(
        event_type="innkommende.mottatt",
        resource_type="incoming_document",
        description="Incoming supplier e-invoice (EHF) or e-mailed PDF/image stored in Mottatt.",
        fetch_path="/api/v1/companies/{company_id}/mottak",
    ),
    WebhookEventSpec(
        event_type="periodelas.endret",
        resource_type="period_lock",
        description="Monthly accounting period (YYYY-MM) locked or unlocked.",
        fetch_path="/api/v1/companies/{company_id}/periodelas",
    ),
    WebhookEventSpec(
        event_type="bank.transaksjoner_synkronisert",
        resource_type="bank_connected_account",
        description=(
            "New booked bank transactions synced from a connected PSD2 bank account "
            "into Bankavstemming."
        ),
        fetch_path="/api/v1/companies/{company_id}/betalinger/bankkobling/kontoer",
    ),
    WebhookEventSpec(
        event_type="bank.betaling_oppdatert",
        resource_type="bank_payment_instruction",
        description=(
            "Live PSD2 payment or payroll instruction changed status "
            "(for example PartlySigned, InProgress, Completed, Rejected, or Cancelled)."
        ),
        fetch_path="/api/v1/companies/{company_id}/betalinger/bankkobling/betalinger/{resource_id}",
    ),
    WebhookEventSpec(
        event_type="bank.samtykke_utloper",
        resource_type="bank_consent",
        description=(
            "PSD2 bank account consent entered expiring-soon (utlop_snart) or expired "
            "(utlopt) status and needs BankID renewal."
        ),
        fetch_path="/api/v1/companies/{company_id}/betalinger/bankkobling/samtykke/{resource_id}",
    ),
)
WEBHOOK_EVENTS: tuple[str, ...] = tuple(spec.event_type for spec in WEBHOOK_EVENT_CATALOG)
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


_WEBHOOK_FALLBACK_KDF_INFO = b"myntos-webhook-secret-fernet-v1"


def _cipher(settings: Settings | None = None) -> Fernet | MultiFernet:
    from cryptography.fernet import MultiFernet

    from myntos.auth.idporten.vault import derive_domain_fernet_key

    cfg = settings or get_settings()
    dedicated = cfg.webhook_encryption_key.strip()
    key = dedicated or cfg.totp_encryption_key.strip() or cfg.government_token_key.strip()
    if not key:
        raise WebhookNotAvailableError(
            "utgående webhooks er ikke slått på i denne installasjonen "
            "(WEBHOOK_ENCRYPTION_KEY mangler)"
        )
    try:
        raw = key.encode("ascii")
        base_fernet = Fernet(raw)
        if dedicated:
            return base_fernet
        derived = derive_domain_fernet_key(raw, info=_WEBHOOK_FALLBACK_KDF_INFO)
        return MultiFernet([Fernet(derived), base_fernet])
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
    data: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """Build ``(event_id, canonical_json)`` containing strictly non-PII event metadata."""
    resolved_id = event_id or str(uuid.uuid4())
    timestamp = as_utc(occurred_at or utc_now()).isoformat()
    payload: dict[str, Any] = {
        "company_id": company_id,
        "event_id": resolved_id,
        "event_type": event_type,
        "occurred_at": timestamp,
        "resource_id": str(resource_id),
        "resource_type": resource_type,
    }
    if data is not None:
        payload["data"] = data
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
    offset: int = 0,
    status: str | None = None,
    event_type: str | None = None,
) -> list[WebhookDelivery]:
    """List recent deliveries for one company-owned endpoint, newest first."""
    endpoint = await get_endpoint(db, company=company, webhook_id=webhook_id)
    bounded = max(1, min(limit, MAX_DELIVERY_LIMIT))
    safe_offset = max(0, offset)
    query = select(WebhookDelivery).where(
        WebhookDelivery.company_id == company.id,
        WebhookDelivery.endpoint_id == endpoint.id,
    )
    if status is not None and status.strip():
        query = query.where(WebhookDelivery.status == status.strip())
    if event_type is not None and event_type.strip():
        query = query.where(WebhookDelivery.event_type == event_type.strip())
    rows = await db.scalars(
        query.order_by(WebhookDelivery.id.desc()).offset(safe_offset).limit(bounded)
    )
    return list(rows)


# --- Delivery & Dispatch -------------------------------------------------------------


@dataclass(frozen=True)
class _HttpDeliveryOutcome:
    status: str  # "delivered" | "failed"
    http_status: int | None
    error_code: str | None
    delivered_at: datetime | None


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

    try:
        validate_webhook_url(url, allow_insecure=cfg.webhook_allow_insecure_urls)
        if resolver is not None and transport is not None:
            await verify_host_addresses_async(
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
    endpoint = await get_endpoint(db, company=company, webhook_id=webhook_id)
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
) -> None:
    """Deliver queued ``WebhookDelivery`` rows in the background after commit.

    Each delivery loads its metadata in a short session, executes the outbound
    HTTP POST with **no** database connection or transaction held, and then
    records the outcome in a second short session so slow receivers cannot pin
    pool connections or fail sibling deliveries.
    """
    if not delivery_ids:
        return
    for delivery_id in delivery_ids:
        try:
            async with sessions() as db:
                delivery = await db.get(WebhookDelivery, delivery_id)
                if delivery is None or delivery.status == "delivered":
                    continue
                endpoint = await db.get(WebhookEndpoint, delivery.endpoint_id)
                if (
                    endpoint is None
                    or not endpoint.active
                    or endpoint.company_id != delivery.company_id
                ):
                    continue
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

            async with sessions() as db:
                row = await db.get(WebhookDelivery, delivery_id)
                if row is None or row.status == "delivered":
                    continue
                row.attempts += 1
                row.status = outcome.status
                row.http_status = outcome.http_status
                row.error_code = outcome.error_code
                if outcome.delivered_at is not None:
                    row.delivered_at = outcome.delivered_at
                await db.commit()
        except Exception:
            logger.exception("Background webhook delivery failed for delivery %d", delivery_id)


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
    deliveries = await dispatch_event(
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
        deliver_queued_by_ids,
        sessions_provider(),
        delivery_ids,
        transport=transport_provider(),
    )
    return delivery_ids

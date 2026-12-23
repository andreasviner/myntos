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

import json
import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import as_utc, utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.identity.models import User
from myntos.domain.ledger.models import Company
from myntos.domain.webhooks.crypto import (
    _WEBHOOK_FALLBACK_KDF_INFO as _WEBHOOK_FALLBACK_KDF_INFO,
)
from myntos.domain.webhooks.crypto import (
    WEBHOOK_SECRET_PREFIX as WEBHOOK_SECRET_PREFIX,
)
from myntos.domain.webhooks.crypto import (
    WebhookReencryptSummary as WebhookReencryptSummary,
)
from myntos.domain.webhooks.crypto import (
    _cipher as _cipher,
)
from myntos.domain.webhooks.crypto import (
    compute_signature as compute_signature,
)
from myntos.domain.webhooks.crypto import (
    generate_signing_secret as generate_signing_secret,
)
from myntos.domain.webhooks.crypto import (
    is_webhooks_configured as is_webhooks_configured,
)
from myntos.domain.webhooks.crypto import (
    open_secret as open_secret,
)
from myntos.domain.webhooks.crypto import (
    reencrypt_webhook_secrets as reencrypt_webhook_secrets,
)
from myntos.domain.webhooks.crypto import (
    seal_secret as seal_secret,
)
from myntos.domain.webhooks.crypto import (
    verify_signature as verify_signature,
)
from myntos.domain.webhooks.delivery import (
    _QUEUED_SWEEP_BATCH_LIMIT as _QUEUED_SWEEP_BATCH_LIMIT,
)
from myntos.domain.webhooks.delivery import (
    _QUEUED_SWEEP_FIRST_DELAY_SECONDS as _QUEUED_SWEEP_FIRST_DELAY_SECONDS,
)
from myntos.domain.webhooks.delivery import (
    _QUEUED_SWEEP_INTERVAL_SECONDS as _QUEUED_SWEEP_INTERVAL_SECONDS,
)
from myntos.domain.webhooks.delivery import (
    _QUEUED_SWEEP_MIN_AGE_SECONDS as _QUEUED_SWEEP_MIN_AGE_SECONDS,
)
from myntos.domain.webhooks.delivery import (
    WEBHOOK_AUTO_RETRY_MAX_ATTEMPTS as WEBHOOK_AUTO_RETRY_MAX_ATTEMPTS,
)
from myntos.domain.webhooks.delivery import (
    WEBHOOK_DELIVERY_RETENTION_DAYS as WEBHOOK_DELIVERY_RETENTION_DAYS,
)
from myntos.domain.webhooks.delivery import (
    WEBHOOK_MAX_DELIVERIES_PER_ENDPOINT as WEBHOOK_MAX_DELIVERIES_PER_ENDPOINT,
)
from myntos.domain.webhooks.delivery import (
    WEBHOOK_RETRY_BACKOFF_SECONDS as WEBHOOK_RETRY_BACKOFF_SECONDS,
)
from myntos.domain.webhooks.delivery import (
    _HttpDeliveryOutcome as _HttpDeliveryOutcome,
)
from myntos.domain.webhooks.delivery import (
    _is_transient_failure as _is_transient_failure,
)
from myntos.domain.webhooks.delivery import (
    _send_webhook_http as _send_webhook_http,
)
from myntos.domain.webhooks.delivery import (
    deliver_queued_by_ids as deliver_queued_by_ids,
)
from myntos.domain.webhooks.delivery import (
    deliver_record as deliver_record,
)
from myntos.domain.webhooks.delivery import (
    dispatch_event as dispatch_event,
)
from myntos.domain.webhooks.delivery import (
    prune_old_deliveries as prune_old_deliveries,
)
from myntos.domain.webhooks.delivery import (
    retry_delivery as retry_delivery,
)
from myntos.domain.webhooks.delivery import (
    schedule_event as schedule_event,
)
from myntos.domain.webhooks.delivery import (
    send_test_ping as send_test_ping,
)
from myntos.domain.webhooks.delivery import (
    sweep_queued_deliveries as sweep_queued_deliveries,
)
from myntos.domain.webhooks.delivery import (
    sweep_regularly as sweep_regularly,
)
from myntos.domain.webhooks.errors import (
    InvalidWebhookDataError,
    InvalidWebhookEventsError,
    WebhookNotFoundError,
)
from myntos.domain.webhooks.models import WebhookDelivery, WebhookEndpoint
from myntos.domain.webhooks.ssrf import (
    HostResolver as HostResolver,
)
from myntos.domain.webhooks.ssrf import (
    build_ssrf_transport as build_ssrf_transport,
)
from myntos.domain.webhooks.ssrf import (
    validate_webhook_url,
)
from myntos.domain.webhooks.ssrf import (
    verify_host_addresses_async as verify_host_addresses_async,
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

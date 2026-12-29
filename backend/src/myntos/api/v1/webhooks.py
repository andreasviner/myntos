"""Outbound webhooks endpoints (utgående webhooks).

Admin and owner only (``organization:manage``), and closed to every agent and
integration key: these routes declare no key scope so a compromised key can
never register an attacker-controlled URL to exfiltrate company events.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field

from myntos.api.deps import NO_KEY_NEEDED, CurrentCompany, CurrentUser, DbSession
from myntos.core.clock import as_utc
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.domain.webhooks import service as webhook_service
from myntos.domain.webhooks.models import WebhookDelivery, WebhookEndpoint

router = APIRouter(tags=["webhooks"])


_MAX_PG_INT32 = 2_147_483_647


def _default_transport() -> httpx.AsyncBaseTransport | None:
    return None


def get_webhook_transport() -> httpx.AsyncBaseTransport | None:
    """Return an optional custom HTTP transport for outbound webhook sends.

    Production returns ``None`` so ``httpx.AsyncClient`` uses its default
    transport and performs DNS SSRF verification before every request. Tests
    override this dependency or monkeypatch ``_default_transport`` for offline runs.
    """
    return _default_transport()


WebhookTransport = Annotated[httpx.AsyncBaseTransport | None, Depends(get_webhook_transport)]


class WebhookEndpointResponse(BaseModel):
    id: int
    company_id: int
    name: str
    url: str
    events: list[str]
    secret_prefix: str
    active: bool
    created_at: datetime
    rotated_at: datetime | None
    last_delivery_status: str | None = None
    last_delivery_at: datetime | None = None


class WebhookEndpointCreatedResponse(BaseModel):
    company_id: int
    endpoint: WebhookEndpointResponse
    # Shown once at creation or rotation; stored encrypted with Fernet at rest.
    signing_secret: str


class CreateWebhookRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=1, max_length=500)
    events: list[str] = Field(min_length=1, max_length=50)
    active: bool = True


class UpdateWebhookRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    url: str | None = Field(default=None, min_length=1, max_length=500)
    events: list[str] | None = Field(default=None, min_length=1, max_length=50)
    active: bool | None = None


class WebhookDeliveryResponse(BaseModel):
    id: int
    company_id: int
    endpoint_id: int
    event_type: str
    event_id: str
    payload_json: str
    status: str
    http_status: int | None
    attempts: int
    error_code: str | None
    created_at: datetime
    delivered_at: datetime | None


def _optional_utc(moment: datetime | None) -> datetime | None:
    return None if moment is None else as_utc(moment)


def _endpoint_response(
    endpoint: WebhookEndpoint,
    *,
    last_delivery_status: str | None = None,
    last_delivery_at: datetime | None = None,
) -> WebhookEndpointResponse:
    return WebhookEndpointResponse(
        id=endpoint.id,
        company_id=endpoint.company_id,
        name=endpoint.name,
        url=endpoint.url,
        events=list(endpoint.events or []),
        secret_prefix=endpoint.secret_prefix,
        active=endpoint.active,
        created_at=as_utc(endpoint.created_at),
        rotated_at=_optional_utc(endpoint.rotated_at),
        last_delivery_status=last_delivery_status,
        last_delivery_at=_optional_utc(last_delivery_at),
    )


def _delivery_response(delivery: WebhookDelivery) -> WebhookDeliveryResponse:
    return WebhookDeliveryResponse(
        id=delivery.id,
        company_id=delivery.company_id,
        endpoint_id=delivery.endpoint_id,
        event_type=delivery.event_type,
        event_id=delivery.event_id,
        payload_json=delivery.payload_json,
        status=delivery.status,
        http_status=delivery.http_status,
        attempts=delivery.attempts,
        error_code=delivery.error_code,
        created_at=as_utc(delivery.created_at),
        delivered_at=_optional_utc(delivery.delivered_at),
    )


class WebhookEventInfoResponse(BaseModel):
    event_type: str
    resource_type: str
    description: str
    fetch_path: str
    example_payload: dict[str, object]


class WebhookEventsCatalogResponse(BaseModel):
    signature_header: str
    timestamp_header: str
    event_header: str
    delivery_header: str
    signature_algorithm: str
    events: list[WebhookEventInfoResponse]


@router.get("/webhooks/events", openapi_extra=NO_KEY_NEEDED)
async def list_webhook_events() -> WebhookEventsCatalogResponse:
    """Public machine-readable catalog of every outbound webhook event and signing header.

    No credentials required. Lists every subscribable ``event_type``, its
    ``resource_type``, the authenticated API path to fetch the full resource
    after receiving a non-PII ping, an ``example_payload``, and the exact
    HMAC-SHA256 verification headers (``X-Myntos-Signature`` over
    ``"{X-Myntos-Timestamp}.{raw_body}"``).
    """
    return WebhookEventsCatalogResponse(
        signature_header="X-Myntos-Signature",
        timestamp_header="X-Myntos-Timestamp",
        event_header="X-Myntos-Event",
        delivery_header="X-Myntos-Delivery",
        signature_algorithm="HMAC-SHA256 hex prefixed with 'sha256=' over '{timestamp}.{raw_body}'",
        events=[
            WebhookEventInfoResponse(
                event_type=spec.event_type,
                resource_type=spec.resource_type,
                description=spec.description,
                fetch_path=spec.fetch_path,
                example_payload={
                    "company_id": 1,
                    "event_id": "550e8400-e29b-41d4-a716-446655440000",
                    "event_type": spec.event_type,
                    "occurred_at": "2026-11-29T12:00:00+00:00",
                    "resource_id": "2026-11" if spec.resource_type == "period_lock" else "42",
                    "resource_type": spec.resource_type,
                },
            )
            for spec in webhook_service.WEBHOOK_EVENT_CATALOG
        ],
    )


@router.get("/companies/{company_id}/webhooks")
async def list_webhooks(
    context: CurrentCompany,
    db: DbSession,
) -> list[WebhookEndpointResponse]:
    """List outbound webhook endpoints configured for this company.

    Returns each endpoint's name, target HTTPS URL, subscribed events,
    non-secret ``secret_prefix`` (first 10 characters), active status, and most
    recent delivery status. Raw signing secrets are never returned here.

    Requires ``organization:manage`` (Administrator or Owner). Closed to all
    agent keys and integration keys.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    items = await webhook_service.list_endpoints(db, company=context.company)
    return [
        _endpoint_response(
            item.endpoint,
            last_delivery_status=item.last_delivery_status,
            last_delivery_at=item.last_delivery_at,
        )
        for item in items
    ]


@router.post("/companies/{company_id}/webhooks", status_code=status.HTTP_201_CREATED)
async def create_webhook(
    payload: CreateWebhookRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> WebhookEndpointCreatedResponse:
    """Register an outbound HTTPS webhook endpoint and return its one-time signing secret.

    The target URL must use ``https://`` with a public host and no embedded
    credentials; localhost, loopback, RFC 1918 private IPs, link-local ranges
    (including cloud metadata ``169.254.169.254``), CGNAT, and IPv6 ULA/local
    addresses are rejected to prevent SSRF.

    ``events`` must be a non-empty subset of the subscribable events listed by
    ``GET /api/v1/webhooks/events`` (``faktura.utstedt``, ``faktura.betalt``,
    ``faktura.kreditert``, ``faktura.sendt``, ``bilag.bokfort``,
    ``leverandorfaktura.bokfort``, ``leverandorfaktura.betalt``,
    ``innkommende.mottatt``, ``periodelas.endret``,
    ``bank.transaksjoner_synkronisert``, ``bank.betaling_oppdatert``, and
    ``bank.samtykke_utloper``). Outbound payloads
    contain only non-PII event metadata signed with
    ``X-Myntos-Signature: sha256=<HMAC-SHA256>`` over
    ``"{X-Myntos-Timestamp}.{body}"``.

    The raw ``signing_secret`` (``whsec_...``) is shown once here and stored
    encrypted at rest with Fernet.

    Refusals: 403 ``permission_denied``; 422 ``invalid_webhook_url``,
    ``invalid_webhook_events``, or ``invalid_webhook_data``; 503
    ``webhook_not_available`` when no Fernet encryption key is configured.
    Requires ``organization:manage``; closed to all agent and integration keys.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    require_non_test_company(context.company, feature="Utgående webhooks")
    created = await webhook_service.create_endpoint(
        db,
        company=context.company,
        user=user,
        name=payload.name,
        url=payload.url,
        events=payload.events,
        active=payload.active,
    )
    return WebhookEndpointCreatedResponse(
        company_id=context.company.id,
        endpoint=_endpoint_response(created.endpoint),
        signing_secret=created.signing_secret,
    )


@router.patch("/companies/{company_id}/webhooks/{webhook_id}")
async def update_webhook(
    webhook_id: int,
    payload: UpdateWebhookRequest,
    context: CurrentCompany,
    db: DbSession,
) -> WebhookEndpointResponse:
    """Update a webhook endpoint's name, HTTPS URL, subscribed events, or active flag.

    Only fields included in the JSON body are changed. A new URL passes the
    same strict HTTPS and SSRF checks as endpoint creation.

    Refusals: 403 ``permission_denied``; 404 ``webhook_not_found``; 422
    ``invalid_webhook_url``, ``invalid_webhook_events``, or
    ``invalid_webhook_data``. Requires ``organization:manage``; closed to all
    agent and integration keys.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    fields = payload.model_fields_set
    updated = await webhook_service.update_endpoint(
        db,
        company=context.company,
        webhook_id=webhook_id,
        name=payload.name
        if "name" in fields and payload.name is not None
        else webhook_service.UNSET,
        url=payload.url if "url" in fields and payload.url is not None else webhook_service.UNSET,
        events=payload.events
        if "events" in fields and payload.events is not None
        else webhook_service.UNSET,
        active=payload.active
        if "active" in fields and payload.active is not None
        else webhook_service.UNSET,
    )
    return _endpoint_response(updated)


@router.delete(
    "/companies/{company_id}/webhooks/{webhook_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_webhook(
    webhook_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> None:
    """Delete a webhook endpoint and its recorded delivery history permanently.

    Refusals: 403 ``permission_denied``; 404 ``webhook_not_found``. Requires
    ``organization:manage``; closed to all agent and integration keys.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    await webhook_service.delete_endpoint(db, company=context.company, webhook_id=webhook_id)


@router.post("/companies/{company_id}/webhooks/{webhook_id}/roter")
async def rotate_webhook_secret(
    webhook_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> WebhookEndpointCreatedResponse:
    """Rotate the HMAC-SHA256 signing secret for a webhook endpoint.

    Generates a fresh ``whsec_...`` secret, seals it with Fernet, updates
    ``secret_prefix`` and ``rotated_at``, and returns the new raw secret once.
    Subsequent deliveries sign immediately with the rotated secret.

    Refusals: 403 ``permission_denied``; 404 ``webhook_not_found``; 503
    ``webhook_not_available``. Requires ``organization:manage``; closed to all
    agent and integration keys.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    rotated = await webhook_service.rotate_secret(
        db, company=context.company, webhook_id=webhook_id
    )
    return WebhookEndpointCreatedResponse(
        company_id=context.company.id,
        endpoint=_endpoint_response(rotated.endpoint),
        signing_secret=rotated.signing_secret,
    )


@router.post("/companies/{company_id}/webhooks/{webhook_id}/test")
async def test_webhook(
    webhook_id: int,
    context: CurrentCompany,
    db: DbSession,
    transport: WebhookTransport,
) -> WebhookDeliveryResponse:
    """Send a signed ``webhook.test`` ping to the endpoint and return the delivery result.

    Signs the non-PII test payload with the endpoint's HMAC-SHA256 secret and
    records the HTTP status, attempt count, and any error code in delivery
    history. Redirects (3xx) and private/local DNS resolutions are rejected.

    Refusals: 403 ``permission_denied``; 404 ``webhook_not_found``; 503
    ``webhook_not_available``. Requires ``organization:manage``; closed to all
    agent and integration keys.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    require_non_test_company(context.company, feature="Utgående webhooks")
    delivery = await webhook_service.send_test_ping(
        db, company=context.company, webhook_id=webhook_id, transport=transport
    )
    return _delivery_response(delivery)


@router.get("/companies/{company_id}/webhooks/{webhook_id}/leveringer")
async def list_webhook_deliveries(
    webhook_id: int,
    context: CurrentCompany,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=_MAX_PG_INT32)] = 0,
    status_filter: Annotated[str | None, Query(alias="status", max_length=32)] = None,
    event_type: Annotated[str | None, Query(max_length=64)] = None,
) -> list[WebhookDeliveryResponse]:
    """List recent outbound delivery records for one webhook endpoint, newest first.

    Shows event type, UUID ``event_id``, non-PII ``payload_json``, status
    (``queued``, ``delivered``, or ``failed``), HTTP status code, attempt count,
    error code, and timestamps. Filter optionally by ``status`` and
    ``event_type``, and paginate with ``limit`` (1-200, default 50) and
    ``offset`` (default 0).

    Refusals: 403 ``permission_denied``; 404 ``webhook_not_found``. Requires
    ``organization:manage``; closed to all agent and integration keys.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    deliveries = await webhook_service.list_deliveries(
        db,
        company=context.company,
        webhook_id=webhook_id,
        limit=limit,
        offset=offset,
        status=status_filter,
        event_type=event_type,
    )
    return [_delivery_response(item) for item in deliveries]


@router.post("/companies/{company_id}/webhooks/{webhook_id}/leveringer/{delivery_id}/send-pa-nytt")
async def retry_webhook_delivery(
    webhook_id: int,
    delivery_id: int,
    context: CurrentCompany,
    db: DbSession,
    transport: WebhookTransport,
) -> WebhookDeliveryResponse:
    """Re-send a previously recorded webhook delivery with a fresh timestamp and HMAC signature.

    Useful when a receiver was temporarily down or misconfigured during the
    initial event dispatch. Re-validates the endpoint URL and DNS against SSRF
    rules before sending, increments ``attempts``, and updates delivery status.

    Refusals: 403 ``permission_denied``; 404 ``webhook_not_found``; 503
    ``webhook_not_available``. Requires ``organization:manage``; closed to all
    agent and integration keys.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    require_non_test_company(context.company, feature="Utgående webhooks")
    delivery = await webhook_service.retry_delivery(
        db,
        company=context.company,
        webhook_id=webhook_id,
        delivery_id=delivery_id,
        transport=transport,
    )
    return _delivery_response(delivery)

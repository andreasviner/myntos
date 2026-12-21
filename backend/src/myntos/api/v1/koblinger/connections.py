"""Company-scoped routes for managing third-party webshop, payment, and POS connections."""

from __future__ import annotations

from collections import Counter

from fastapi import APIRouter, Response, status

from myntos import ext
from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_write,
)
from myntos.api.v1.koblinger.schemas import (
    CommerceConnectionListResponse,
    CommerceConnectionResponse,
    ConnectionTestResponse,
    ConnectorCatalogResponse,
    CreateConnectionRequest,
    CreateConnectionResponse,
    RotateWebhookSecretResponse,
    SyncConnectionRequest,
    SyncConnectionResponse,
    UpdateConnectionRequest,
    catalog_provider_response,
    connection_response,
    sync_response,
    test_result_response,
)
from myntos.core.config import get_settings
from myntos.core.i18n import current_language
from myntos.db.session import release_db_before_io
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.models import AgentKeyScope
from myntos.domain.koblinger import service as koblinger_service
from myntos.domain.koblinger import sync as koblinger_sync
from myntos.domain.koblinger.adapters import get_adapter, list_adapters
from myntos.domain.koblinger.canonical import AuthMode
from myntos.domain.koblinger.errors import InvalidConnectorConfigError
from myntos.domain.ledger.test_company import require_non_test_company

router = APIRouter(tags=["tilkoblinger"])


def _public_api_url() -> str:
    return ext.brand().public_api_url


@router.get(
    "/companies/{company_id}/koblinger/katalog",
    response_model=ConnectorCatalogResponse,
    openapi_extra=KEY_READ,
)
async def get_connector_catalog(
    context: CurrentCompany,
    db: DbSession,
) -> ConnectorCatalogResponse:
    """List every supported third-party webshop, payment-provider, and POS connector.

    Returns each provider's localized description, category (``nettbutikk``,
    ``betaling``, ``kassasystem``, ``webhook``), setup instructions, dynamic
    credential/configuration field schemas, OAuth availability, and how many
    connections of that provider the company currently holds. All connectors
    are included at 0 kr on every plan.

    Requires ``ledger:read``. Callable with a ``read`` agent key.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await koblinger_service.list_connections(db, context.company)
    counts = Counter(conn.provider for conn, _, _ in rows)
    settings = get_settings()
    is_en = current_language() == "en"
    return ConnectorCatalogResponse(
        company_id=context.company.id,
        providers=[
            catalog_provider_response(
                adapter,
                is_en=is_en,
                oauth_available=adapter.oauth_configured(settings),
                active_count=counts.get(adapter.manifest.slug, 0),
            )
            for adapter in list_adapters()
        ],
    )


@router.get(
    "/companies/{company_id}/koblinger",
    response_model=CommerceConnectionListResponse,
    openapi_extra=KEY_READ,
)
async def list_company_connections(
    context: CurrentCompany,
    db: DbSession,
) -> CommerceConnectionListResponse:
    """List all third-party webshop, payment, and POS connections configured for the company.

    Returns connection status, sync health, pending/needs-review event counts,
    non-secret accounting mapping defaults, and webhook endpoint URLs. Stored
    API keys, OAuth tokens, and webhook signing secrets are never returned.

    Requires ``ledger:read``. Callable with a ``read`` agent key.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await koblinger_service.list_connections(db, context.company)
    api_url = _public_api_url()
    return CommerceConnectionListResponse(
        company_id=context.company.id,
        connections=[
            connection_response(
                conn,
                get_adapter(conn.provider),
                public_api_url=api_url,
                pending_events=pending,
                needs_review_events=review,
            )
            for conn, pending, review in rows
        ],
    )


@router.post(
    "/companies/{company_id}/koblinger",
    response_model=CreateConnectionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_company_connection(
    payload: CreateConnectionRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> CreateConnectionResponse:
    """Connect a third-party webshop, payment gateway, POS, or signed webhook to the company.

    Validates credentials and external HTTPS URLs (with SSRF protection),
    optionally tests live provider connectivity when ``verify_connection=true``,
    encrypts credentials with AES-256-GCM at rest, and returns any newly
    generated webhook signing secret once.

    Requires ``organization:manage`` (owner or admin). Closed to agent keys:
    connecting external providers and storing credentials is an owner/admin decision.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    require_non_test_company(context.company, feature="tredjepartstilkoblinger")
    adapter = get_adapter(payload.provider)
    effective_auth = payload.auth_mode or adapter.manifest.auth_modes[0]
    if effective_auth is AuthMode.OAUTH2:
        raise InvalidConnectorConfigError(
            "OAuth-tilkoblinger må opprettes via OAuth-flyten (/koblinger/oauth/{provider}/start)"
        )
    await koblinger_service.assert_connection_capacity(db, context.company)
    clean_creds, clean_cfg = adapter.validate_inputs(
        auth_mode=effective_auth,
        credentials=payload.credentials,
        config=payload.config,
    )
    clean_cfg = koblinger_service._validate_accounting_config(clean_cfg)

    test_res: ConnectionTestResponse | None = None
    if payload.verify_connection and effective_auth is AuthMode.API_KEY:
        await release_db_before_io(db)
        raw_res = await koblinger_sync.test_connection_live(
            provider=adapter.manifest.slug,
            credentials=clean_creds,
            config=clean_cfg,
        )
        test_res = test_result_response(raw_res, is_en=current_language() == "en")

    created = await koblinger_service.create_connection(
        db,
        company=context.company,
        user=user,
        provider=adapter.manifest.slug,
        display_name=payload.display_name,
        auth_mode=effective_auth,
        credentials=clean_creds,
        config=clean_cfg,
        webhook_secret=payload.webhook_secret,
        auto_post=payload.auto_post,
        sync_interval_minutes=payload.sync_interval_minutes,
    )
    return CreateConnectionResponse(
        connection=connection_response(
            created.connection,
            adapter,
            public_api_url=_public_api_url(),
        ),
        webhook_secret=created.webhook_secret,
        test_result=test_res,
    )


@router.patch(
    "/companies/{company_id}/koblinger/{connection_id}",
    response_model=CommerceConnectionResponse,
)
async def update_company_connection(
    connection_id: int,
    payload: UpdateConnectionRequest,
    context: CurrentCompany,
    db: DbSession,
) -> CommerceConnectionResponse:
    """Update a third-party connection's settings, credentials, mapping defaults, or auto-post.

    Omitted credential fields stay untouched so you can change VAT/account defaults
    or pause syncing without re-entering API keys.

    Requires ``organization:manage``. Closed to agent keys. Returns 404 when
    ``connection_id`` does not belong to this company.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    require_non_test_company(context.company, feature="tredjepartstilkoblinger")
    conn = await koblinger_service.update_connection(
        db,
        company=context.company,
        connection_id=connection_id,
        display_name=payload.display_name,
        status=payload.status,
        credentials=payload.credentials,
        config=payload.config,
        webhook_secret=payload.webhook_secret,
        auto_post=payload.auto_post,
        sync_interval_minutes=payload.sync_interval_minutes,
    )
    return connection_response(conn, get_adapter(conn.provider), public_api_url=_public_api_url())


@router.delete(
    "/companies/{company_id}/koblinger/{connection_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_company_connection(
    connection_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Disconnect and delete a third-party connection and its stored credentials.

    Already-booked vouchers in journal ``BILAG`` remain untouched and immutable
    as required by bokføringsloven.

    Requires ``organization:manage``. Closed to agent keys.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    await koblinger_service.delete_connection(
        db, company=context.company, connection_id=connection_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/companies/{company_id}/koblinger/{connection_id}/test",
    response_model=ConnectionTestResponse,
)
async def test_company_connection(
    connection_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> ConnectionTestResponse:
    """Verify live API connectivity for an existing third-party connection.

    Requires ``organization:manage``. Closed to agent keys. Returns 400
    ``connector_auth`` if the provider rejects credentials or 502 ``connector_sync``
    if the provider cannot be reached.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    require_non_test_company(context.company, feature="tredjepartstilkoblinger")
    conn = await koblinger_service.get_connection(db, context.company, connection_id)
    provider_slug = conn.provider
    stored_creds = koblinger_service.parse_stored_credentials(conn)
    stored_cfg = dict(conn.config_json or {})
    await release_db_before_io(db)
    result = await koblinger_sync.test_connection_live(
        provider=provider_slug,
        credentials=stored_creds,
        config=stored_cfg,
    )
    return test_result_response(result, is_en=current_language() == "en")


@router.post(
    "/companies/{company_id}/koblinger/{connection_id}/roter-webhook",
    response_model=RotateWebhookSecretResponse,
)
async def rotate_connection_webhook_secret(
    connection_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> RotateWebhookSecretResponse:
    """Rotate the inbound HMAC-SHA256 signing secret for a webhook-capable connection.

    Returns the new plaintext secret once; immediately invalidates the old secret.
    Requires ``organization:manage``. Closed to agent keys.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    require_non_test_company(context.company, feature="tredjepartstilkoblinger")
    conn, secret = await koblinger_service.rotate_webhook_secret(
        db, company=context.company, connection_id=connection_id
    )
    return RotateWebhookSecretResponse(
        connection=connection_response(
            conn, get_adapter(conn.provider), public_api_url=_public_api_url()
        ),
        webhook_secret=secret,
    )


@router.post(
    "/companies/{company_id}/koblinger/{connection_id}/synkroniser",
    response_model=SyncConnectionResponse,
    openapi_extra=key_write("synkronisere tilkoblet nettbutikk eller kassasystem"),
)
async def sync_company_connection(
    connection_id: int,
    context: CurrentCompany,
    db: DbSession,
    payload: SyncConnectionRequest | None = None,
) -> SyncConnectionResponse:
    """Pull new settlements or daily sales from a connected webshop, payment provider, or POS.

    Translates provider records into canonical multi-VAT events in the staging
    queue (deduplicated by ``external_event_id``). If the connection has opt-in
    ``auto_post=true``, unambiguous balanced events are booked automatically while
    any event with missing/conflicting VAT or period warnings stays in
    ``needs_review`` for human confirmation.

    Requires ``ledger:write``. Callable with a ``write`` agent key.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(context.company, feature="tredjepartstilkoblinger")
    conn = await koblinger_service.get_connection(db, context.company, connection_id)
    # A write-only agent key may stage synced events into the review queue, but
    # must never bypass the `post` scope gate by triggering irreversible auto_post.
    allow_auto_post = context.agent_key is None or AgentKeyScope.POST in context.agent_key.scope_set
    result = await koblinger_sync.sync_connection(
        db,
        company=context.company,
        connection=conn,
        since=payload.since if payload else None,
        until=payload.until if payload else None,
        allow_auto_post=allow_auto_post,
    )
    return sync_response(context.company.id, conn.id, result)

"""Generic OAuth 2.0 start and callback endpoints for OAuth-capable commerce adapters.

Activates automatically for any provider whose optional platform client credentials
are configured in ``.env`` (Shopify, Stripe Connect, Zettle, SumUp). Uses a
single-use server-side :class:`~myntos.domain.koblinger.models.CommerceOAuthAttempt`
row paired with the initiating browser's host-only flow cookie (:func:`bind_flow` /
:func:`started_here`) and live authenticated user session + permission + 2FA check.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from datetime import timedelta
from typing import Annotated, Any, cast
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import CursorResult, select, update

from myntos import ext
from myntos.api.deps import (
    CurrentCompany,
    CurrentUser,
    DbSession,
    OptionalSession,
    OptionalUser,
    bind_flow,
    started_here,
)
from myntos.api.deps_cookies import clear_flow
from myntos.api.v1.koblinger.schemas import OAuthStartRequest, OAuthStartResponse
from myntos.auth import passkeys
from myntos.auth.passkeys import PasskeyError
from myntos.auth.tokens import hash_token
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.db.session import release_db_before_io
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.errors import IdentityError
from myntos.domain.identity.models import CompanyMembership
from myntos.domain.koblinger import service as koblinger_service
from myntos.domain.koblinger import sync as koblinger_sync
from myntos.domain.koblinger.adapters import get_adapter
from myntos.domain.koblinger.adapters.base import normalize_shopify_domain
from myntos.domain.koblinger.canonical import AuthMode
from myntos.domain.koblinger.errors import (
    ConnectorAuthError,
    ConnectorOAuthNotConfiguredError,
    KoblingerError,
)
from myntos.domain.koblinger.models import CommerceOAuthAttempt
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.domain.webhooks.errors import InvalidWebhookUrlError

logger = logging.getLogger(__name__)

router = APIRouter(tags=["tilkoblinger"])

_STATE_TTL_SECONDS = 900


def _callback_redirect_uri() -> str:
    return f"{ext.brand().public_api_url.rstrip('/')}/api/v1/koblinger/oauth/callback"


def _frontend_return_url(params: dict[str, str]) -> str:
    base = ext.brand().website_url.rstrip("/")
    return f"{base}/organisasjon/?{urlencode(params)}#tredjepart"


def _redirect(params: dict[str, str], *, clear_state: str | None = None) -> RedirectResponse:
    response = RedirectResponse(
        url=_frontend_return_url(params),
        status_code=status.HTTP_302_FOUND,
    )
    if clear_state:
        clear_flow(response, clear_state)
    return response


def _verify_shopify_callback_hmac(request: Request, *, expected_shop: str) -> None:
    """Verify Shopify's mandatory OAuth callback ``shop`` and ``hmac`` parameters (fail-closed)."""
    settings = get_settings()
    secret = settings.shopify_client_secret.get_secret_value().strip()
    if not secret:
        raise ConnectorAuthError("Shopify OAuth-hemmelighet er ikke konfigurert")
    shop_param = (request.query_params.get("shop") or "").strip()
    if not shop_param:
        raise ConnectorAuthError("Shopify callback mangler shop-parameter")
    normalized_shop = normalize_shopify_domain(shop_param)
    if normalized_shop != expected_shop:
        raise ConnectorAuthError("Shopify callback shop-domene samsvarer ikke")
    provided_hmac = (request.query_params.get("hmac") or "").strip().lower()
    if not provided_hmac:
        raise ConnectorAuthError("Shopify callback mangler HMAC-signatur")
    pairs = sorted(
        (k, v) for k, v in request.query_params.multi_items() if k not in {"hmac", "signature"}
    )
    message = urlencode(pairs)
    expected = (
        hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256)
        .hexdigest()
        .encode("ascii")
    )
    if not hmac.compare_digest(expected, provided_hmac.encode("utf-8")):
        raise ConnectorAuthError("ugyldig Shopify OAuth HMAC-signatur")


@router.post(
    "/companies/{company_id}/koblinger/oauth/{provider}/start",
    response_model=OAuthStartResponse,
)
async def start_connector_oauth(
    provider: str,
    payload: OAuthStartRequest,
    response: Response,
    db: DbSession,
    context: CurrentCompany,
    user: CurrentUser,
) -> OAuthStartResponse:
    """Start an OAuth 2.0 connection flow for an OAuth-enabled third-party provider.

    Requires ``organization:manage`` (owner or admin). Closed to agent keys.
    Returns 400 ``connector_o_auth_not_configured`` when platform OAuth app
    credentials are not configured in this deployment.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    require_non_test_company(context.company, feature="tredjepartstilkoblinger")
    settings = get_settings()
    adapter = get_adapter(provider)
    if not adapter.oauth_configured(settings):
        raise ConnectorOAuthNotConfiguredError(
            f"OAuth-tilkobling for {adapter.manifest.name} er ikke aktivert i denne "
            "installasjonen. Bruk API-nøkkel i stedet."
        )
    await koblinger_service.assert_connection_capacity(db, context.company)
    koblinger_service._require_secret_encryption_in_production()
    _, clean_cfg = adapter.validate_inputs(
        auth_mode=AuthMode.OAUTH2,
        credentials={},
        config=payload.config,
    )
    clean_cfg = koblinger_service._validate_accounting_config(clean_cfg)

    state = secrets.token_urlsafe(32)
    now = utc_now()
    lifetime = timedelta(seconds=_STATE_TTL_SECONDS)
    attempt = CommerceOAuthAttempt(
        company_id=context.company.id,
        user_id=user.id,
        provider=adapter.manifest.slug,
        state_hash=hash_token(state),
        display_name=(payload.display_name or "").strip()[:120] or None,
        config_json=clean_cfg,
        created_at=now,
        expires_at=now + lifetime,
    )
    db.add(attempt)
    await db.commit()
    bind_flow(response, state, lifetime)

    url = adapter.build_oauth_authorize_url(
        settings=settings,
        state=state,
        redirect_uri=_callback_redirect_uri(),
        config=clean_cfg,
    )
    return OAuthStartResponse(authorize_url=url)


@router.get("/koblinger/oauth/callback")
async def connector_oauth_callback(
    request: Request,
    db: DbSession,
    signed_in: OptionalUser,
    current_session: OptionalSession,
    code: Annotated[str | None, Query()] = None,
    state: Annotated[str | None, Query()] = None,
    error: Annotated[str | None, Query()] = None,
) -> RedirectResponse:
    """Browser OAuth 2.0 return URL completing a third-party commerce connection.

    Verifies the browser flow cookie (:func:`started_here`), live authenticated
    session matching the starter, single-use server-side ``CommerceOAuthAttempt``
    consumption, ``organization:manage`` permission, and company 2FA policy before
    exchanging ``code`` and storing encrypted credentials. Closed to agent keys.
    """
    if error or not code or not state:
        return _redirect({"kobling_status": "avbrutt"}, clear_state=state)

    if not started_here(request, state):
        logger.warning(
            "Commerce OAuth callback rejected: missing or mismatched browser flow cookie"
        )
        return _redirect({"kobling_status": "feil"}, clear_state=state)

    if signed_in is None:
        logger.warning("Commerce OAuth callback rejected: no authenticated user session")
        return _redirect({"kobling_status": "feil"}, clear_state=state)

    provider_hint = "unknown"
    try:
        now = utc_now()
        state_digest = hash_token(state)
        claimed = await db.execute(
            update(CommerceOAuthAttempt)
            .where(
                CommerceOAuthAttempt.state_hash == state_digest,
                CommerceOAuthAttempt.consumed_at.is_(None),
                CommerceOAuthAttempt.expires_at > now,
            )
            .values(consumed_at=now)
            .execution_options(synchronize_session=False)
        )
        if (cast(CursorResult[Any], claimed).rowcount or 0) != 1:
            raise ConnectorAuthError("OAuth-forespørselen er ugyldig, utløpt eller allerede brukt")
        attempt = await db.scalar(
            select(CommerceOAuthAttempt).where(CommerceOAuthAttempt.state_hash == state_digest)
        )
        if attempt is None:
            raise ConnectorAuthError("OAuth-forespørselen ble ikke funnet")
        provider = attempt.provider
        provider_hint = provider
        # Commit consumption immediately so a failed exchange or cross-user attempt
        # can never be replayed, even after subsequent rollback.
        await db.commit()

        if signed_in.id != attempt.user_id:
            raise ConnectorAuthError(
                "innlogget bruker samsvarer ikke med den som startet OAuth-flyten"
            )
        if not signed_in.is_active or signed_in.deleted_at is not None:
            raise ConnectorAuthError("brukerkontoen er ikke aktiv")

        membership = await db.scalar(
            select(CompanyMembership).where(
                CompanyMembership.company_id == attempt.company_id,
                CompanyMembership.user_id == signed_in.id,
            )
        )
        company = await db.scalar(
            select(Company).where(
                Company.id == attempt.company_id,
                Company.closed_at.is_(None),
                Company.is_test.is_(False),
            )
        )
        if membership is None or company is None:
            raise ConnectorAuthError("mangler tilgang til selskapet")
        require_permission(membership.role, Permission.ORGANIZATION_MANAGE)
        await passkeys.assert_company_2fa_satisfied(db, company, signed_in, session=current_session)

        cfg = dict(attempt.config_json or {})
        adapter = get_adapter(provider)
        if provider == "shopify":
            expected_shop = normalize_shopify_domain(str(cfg.get("shop_domain") or ""))
            _verify_shopify_callback_hmac(request, expected_shop=expected_shop)
        await release_db_before_io(db)
        async with koblinger_sync.build_connector_http_client() as http_client:
            creds = await adapter.exchange_oauth_code(
                settings=get_settings(),
                code=code,
                redirect_uri=_callback_redirect_uri(),
                config=cfg,
                http_client=http_client,
            )

        await koblinger_service.create_connection(
            db,
            company=company,
            user=signed_in,
            provider=adapter.manifest.slug,
            display_name=attempt.display_name,
            auth_mode=AuthMode.OAUTH2,
            credentials=creds,
            config=cfg,
        )
        await db.commit()
    except (
        KoblingerError,
        IdentityError,
        PasskeyError,
        InvalidWebhookUrlError,
        httpx.HTTPError,
    ) as err:
        logger.warning(
            "Commerce OAuth callback rejected for provider=%s (%s)",
            provider_hint,
            type(err).__name__,
        )
        await db.rollback()
        return _redirect({"kobling_status": "feil"}, clear_state=state)
    except Exception:
        logger.exception("Commerce OAuth callback failed for provider=%s", provider_hint)
        await db.rollback()
        return _redirect({"kobling_status": "feil"}, clear_state=state)

    return _redirect(
        {"kobling_status": "ok", "kobling_leverandor": provider},
        clear_state=state,
    )

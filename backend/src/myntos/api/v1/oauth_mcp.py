"""HTTP API routes for OAuth 2.1 + PKCE, Streamable HTTP Remote MCP Server,
and Developer Sandbox Companies.

Routes:

- ``GET /.well-known/oauth-protected-resource`` (and ``…/api/v1/mcp``):
  RFC 9728 OAuth 2.0 Protected Resource Metadata for MCP clients
- ``GET /.well-known/oauth-authorization-server`` (and ``…/api/v1/mcp``):
  RFC 8414 OAuth 2.1 Authorization Server Metadata
- ``GET /authorize``: OAuth 2.1 / MCP fallback redirect to ``/oauth-godkjenn/``
- ``GET /api/v1/oauth/metadata``: RFC 8414 OAuth 2.1 Authorization Server Metadata
- ``POST /api/v1/oauth/register``: RFC 7591 Dynamic Client Registration (public PKCE clients)
- ``GET /api/v1/oauth/clients``, ``POST /api/v1/oauth/clients``,
  ``DELETE /api/v1/oauth/clients/{client_id}``: OAuth client management (browser human-only)
- ``POST /api/v1/oauth/authorize``: OAuth 2.1 consent authorization (browser human-only)
- ``POST /api/v1/oauth/token``: PKCE S256 code exchange & refresh rotation
  (accepts both ``application/x-www-form-urlencoded`` and ``application/json``)
- ``POST /api/v1/mcp``, ``GET /api/v1/mcp``: Streamable HTTP Remote MCP JSON-RPC 2.0
  endpoint (Bearer ``myntos_at_…``)
- ``GET /api/v1/sandbox``, ``POST /api/v1/sandbox``,
  ``POST /api/v1/sandbox/{company_id}/nullstill``,
  ``DELETE /api/v1/sandbox/{company_id}``: Developer sandbox companies (browser human-only)
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
from datetime import datetime
from typing import Any, Literal
from urllib.parse import parse_qsl, unquote_plus, urlparse

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from myntos import ext
from myntos.api.deps import (
    NO_KEY_NEEDED,
    CurrentUser,
    DbSession,
    OutgoingMail,
    _bearer_token,
)
from myntos.api.errors import error_code
from myntos.auth import agent_keys, oauth_mcp, passkeys, rate_limit
from myntos.auth.oauth_mcp import (
    InvalidAuthCodeError,
    InvalidOAuthRequestError,
    InvalidPkceVerifierError,
    OAuthClientNotFoundError,
)
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.core.error_messages_en import translate_error_detail
from myntos.core.i18n import current_language, normalize_language
from myntos.core.mail import Mail, Mailer
from myntos.domain.identity.agent_key_mail import key_first_used_mail, key_stopped_mail
from myntos.domain.identity.errors import (
    InvalidAgentTokenError,
    InvalidGrantError,
    NotAnAccessTokenError,
)
from myntos.domain.identity.models import AgentKeyStop
from myntos.domain.ledger import service as ledger_service

logger = logging.getLogger(__name__)

router = APIRouter()
discovery_router = APIRouter()


def _seconds_until(moment: datetime) -> int:
    return max(0, int((as_utc(moment) - utc_now()).total_seconds()))


def _tilgang_url() -> str:
    return get_settings().frontend_base_url.rstrip("/") + "/organisasjon/#tilgang"


async def _send_quietly(post: Mailer, mail: Mail) -> None:
    """Send from a background task; the mailers log failures rather than raise."""
    await post.send(mail)


def _trusted_api_base(request: Request) -> str:
    """Return a canonical API origin, ignoring forged Host headers in production."""
    settings = get_settings()
    raw_base = str(request.base_url).rstrip("/")
    parsed_raw = urlparse(raw_base)
    req_host = (parsed_raw.hostname or "").lower()
    frontend = settings.frontend_base_url.rstrip("/")
    parsed_frontend = urlparse(frontend)
    frontend_host = (parsed_frontend.hostname or "").lower()
    trusted_hosts = {
        (urlparse(origin).hostname or "").lower()
        for origin in (frontend, *settings.all_cors_origins)
        if origin and origin != "*"
    }
    if (
        settings.environment != "production"
        or req_host in trusted_hosts
        or (frontend_host and req_host.endswith(f".{frontend_host}"))
    ):
        # Behind Caddy TLS termination, uvicorn may run without --proxy-headers,
        # leaving request.base_url with scheme="http". Upgrade trusted non-loopback
        # HTTPS origins so RFC 8414 / RFC 9728 metadata never advertises http:// URLs.
        forwarded_proto = (
            (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        )
        if (
            parsed_raw.scheme == "http"
            and req_host not in {"localhost", "127.0.0.1", "::1"}
            and (
                forwarded_proto == "https"
                or (settings.environment == "production" and parsed_frontend.scheme == "https")
            )
        ):
            return f"https://{parsed_raw.netloc}"
        return raw_base
    return frontend


def _mcp_www_authenticate(request: Request, *, error: str | None = None) -> str:
    """Build an RFC 9728 ``WWW-Authenticate`` Bearer challenge pointing to MCP metadata."""
    meta_url = f"{_trusted_api_base(request)}/.well-known/oauth-protected-resource"
    if error:
        return f'Bearer error="{error}", resource_metadata="{meta_url}"'
    return f'Bearer resource_metadata="{meta_url}"'


def _oauth_error_response(
    *,
    status_code: int,
    oauth_error: str,
    code: str,
    detail: str,
) -> JSONResponse:
    """Return an OAuth 2.1 / RFC 6749 error JSON carrying Myntos ``detail`` + ``code`` too."""
    translated = translate_error_detail(code, detail, language=current_language())
    return JSONResponse(
        status_code=status_code,
        content={
            "error": oauth_error,
            "error_description": translated,
            "detail": translated,
            "code": code,
        },
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


def _basic_auth_client_id(request: Request) -> str | None:
    """Extract URL-decoded ``client_id`` from HTTP Basic Auth if provided (RFC 6749 §2.3.1)."""
    header = (request.headers.get("authorization") or "").strip()
    if not header.lower().startswith("basic "):
        return None
    encoded = header[6:].strip()
    if not encoded:
        return None
    try:
        decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    raw_id, sep, _secret = decoded.partition(":")
    if not sep or not raw_id:
        return None
    return unquote_plus(raw_id).strip() or None


def _validate_resource_indicator(resource: str | None, api_base: str) -> None:
    """Validate optional RFC 8707 ``resource`` parameter against this API/MCP server."""
    if not resource:
        return
    cleaned = resource.strip().rstrip("/")
    if not cleaned:
        return
    parsed = urlparse(cleaned)
    api_parsed = urlparse(api_base.rstrip("/"))
    if (
        parsed.scheme.lower() != api_parsed.scheme.lower()
        or (parsed.netloc or "").lower() != (api_parsed.netloc or "").lower()
    ):
        raise InvalidOAuthRequestError(
            "ugyldig resource-parameter: peker ikke mot denne Myntos MCP-serveren"
        )
    allowed_paths = {"", "/api/v1/mcp"}
    if parsed.path.rstrip("/") not in allowed_paths:
        raise InvalidOAuthRequestError(
            "ugyldig resource-parameter: peker ikke mot denne Myntos MCP-serveren"
        )


class OAuthAuthorizeClientInfoResponse(BaseModel):
    """Verified OAuth 2.1 client metadata shown on ``/oauth-godkjenn/`` before consent."""

    client_id: str
    client_name: str
    redirect_uri: str


# --- Schemas ------------------------------------------------------------------


class OAuthMetadataResponse(BaseModel):
    """RFC 8414 OAuth 2.1 Authorization Server Metadata document."""

    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str
    revocation_endpoint: str
    mcp_endpoint: str
    response_types_supported: list[str]
    response_modes_supported: list[str]
    grant_types_supported: list[str]
    code_challenge_methods_supported: list[str]
    token_endpoint_auth_methods_supported: list[str]
    scopes_supported: list[str]


class OAuthProtectedResourceMetadataResponse(BaseModel):
    """RFC 9728 OAuth 2.0 Protected Resource Metadata for Remote MCP discovery."""

    resource: str
    authorization_servers: list[str]
    bearer_methods_supported: list[str]
    scopes_supported: list[str]
    resource_name: str
    resource_documentation: str


class DynamicOAuthClientRegistrationRequest(BaseModel):
    """RFC 7591 Dynamic Client Registration request for public OAuth 2.1 + PKCE clients."""

    model_config = ConfigDict(extra="ignore")

    client_name: str | None = Field(default=None, max_length=120)
    redirect_uris: list[str] = Field(min_length=1, max_length=10)
    grant_types: list[str] | None = None
    response_types: list[str] | None = None
    token_endpoint_auth_method: str | None = Field(default=None, max_length=64)


class DynamicOAuthClientRegistrationResponse(BaseModel):
    """RFC 7591 §3.2.1 Dynamic Client Registration response for a public PKCE client."""

    client_id: str
    client_name: str
    redirect_uris: list[str]
    grant_types: list[str]
    response_types: list[str]
    token_endpoint_auth_method: Literal["none"] = "none"  # noqa: S105 - OAuth method name
    client_id_issued_at: int


class CreateOAuthClientRequest(BaseModel):
    """Register a public OAuth 2.1 + PKCE client."""

    name: str = Field(min_length=1, max_length=120)
    redirect_uris: list[str] = Field(min_length=1, max_length=10)


class OAuthClientResponse(BaseModel):
    """Registered OAuth 2.1 public client."""

    client_id: str
    name: str
    redirect_uris: list[str]
    created_at: datetime


class OAuthAuthorizeRequest(BaseModel):
    """Human consent submission from ``/oauth-godkjenn/`` to mint an authorization code."""

    client_id: str = Field(min_length=1, max_length=64)
    company_id: int = Field(ge=1)
    redirect_uri: str = Field(min_length=1, max_length=512)
    scopes: list[str] = Field(default_factory=lambda: ["read"])
    approval_scopes: list[str] = Field(default_factory=list)
    code_challenge: str = Field(min_length=43, max_length=128)
    code_challenge_method: Literal["S256"] = "S256"
    state: str | None = Field(default=None, max_length=512)


class OAuthAuthorizeResponse(BaseModel):
    """Single-use authorization code returned to the consent page for client redirection."""

    code: str
    redirect_uri: str
    state: str | None
    company_id: int
    scopes: list[str]
    approval_scopes: list[str]
    expires_at: datetime


class OAuthTokenRequest(BaseModel):
    """OAuth 2.1 token exchange (authorization_code + PKCE S256) or refresh_token rotation."""

    model_config = ConfigDict(extra="ignore")

    grant_type: Literal["authorization_code", "refresh_token"]
    client_id: str | None = Field(default=None, max_length=64)
    code: str | None = Field(default=None, max_length=256)
    redirect_uri: str | None = Field(default=None, max_length=512)
    code_verifier: str | None = Field(default=None, max_length=128)
    refresh_token: str | None = Field(default=None, max_length=256)
    resource: str | None = Field(default=None, max_length=512)


class OAuthTokenResponse(BaseModel):
    """OAuth 2.1 token response backed by a Myntos rotating AgentKey chain."""

    access_token: str
    token_type: Literal["Bearer"] = "Bearer"  # noqa: S105 - OAuth scheme name, not a secret
    expires_in: int
    refresh_token: str
    refresh_token_expires_in: int
    scope: str
    approval_scope: str
    company_id: int
    company_name: str


class CreateSandboxRequest(BaseModel):
    """Create a synthetic Norwegian developer sandbox company."""

    name: str | None = Field(default=None, max_length=200)
    template: Literal["as_demo"] = "as_demo"


class SandboxCompanyResponse(BaseModel):
    """Isolated developer sandbox company summary."""

    company_id: int
    name: str
    orgnr: str | None
    template: str
    agent_access_enabled: bool
    created_at: datetime
    last_reset_at: datetime | None


# --- OAuth 2.1 discovery & MCP metadata helpers -------------------------------


def _build_oauth_metadata(request: Request) -> OAuthMetadataResponse:
    settings = get_settings()
    frontend = settings.frontend_base_url.rstrip("/")
    api_base = _trusted_api_base(request)
    return OAuthMetadataResponse(
        issuer=api_base,
        authorization_endpoint=f"{frontend}/oauth-godkjenn/",
        token_endpoint=f"{api_base}/api/v1/oauth/token",
        registration_endpoint=f"{api_base}/api/v1/oauth/register",
        revocation_endpoint=f"{api_base}/api/v1/agent/revoke",
        mcp_endpoint=f"{api_base}/api/v1/mcp",
        response_types_supported=["code"],
        response_modes_supported=["query"],
        grant_types_supported=["authorization_code", "refresh_token"],
        code_challenge_methods_supported=["S256"],
        token_endpoint_auth_methods_supported=["none"],
        scopes_supported=["read", "write", "post"],
    )


def _build_protected_resource_metadata(request: Request) -> OAuthProtectedResourceMetadataResponse:
    settings = get_settings()
    frontend = settings.frontend_base_url.rstrip("/")
    api_base = _trusted_api_base(request)
    brand = ext.brand()
    return OAuthProtectedResourceMetadataResponse(
        resource=f"{api_base}/api/v1/mcp",
        authorization_servers=[api_base],
        bearer_methods_supported=["header"],
        scopes_supported=["read", "write", "post"],
        resource_name=f"{brand.name} MCP",
        resource_documentation=f"{frontend}/llms/help/ai/connect-oauth-and-mcp-clients.md",
    )


# --- Root-level RFC 9728 / RFC 8414 / MCP discovery & fallback routes ---------


@discovery_router.get(
    "/.well-known/oauth-protected-resource",
    tags=["oauth-mcp"],
    summary="RFC 9728 OAuth 2.0 Protected Resource Metadata for MCP",
)
async def well_known_protected_resource(
    request: Request,
) -> OAuthProtectedResourceMetadataResponse:
    """Publish RFC 9728 OAuth 2.0 Protected Resource Metadata for the Remote MCP server.

    Public unauthenticated discovery document read automatically by MCP clients
    (such as Claude, Claude Code, and Cursor) after receiving a 401 Bearer
    challenge from ``/api/v1/mcp``. Points clients to the authorization server
    issuer and supported Myntos scopes (``read``, ``write``, ``post``).
    """
    return _build_protected_resource_metadata(request)


@discovery_router.get(
    "/.well-known/oauth-protected-resource/api/v1/mcp",
    tags=["oauth-mcp"],
    summary="RFC 9728 Protected Resource Metadata (subpath variant)",
)
async def well_known_protected_resource_mcp(
    request: Request,
) -> OAuthProtectedResourceMetadataResponse:
    """Publish RFC 9728 Protected Resource Metadata at the path-inserted MCP resource URL.

    Public unauthenticated discovery document matching RFC 9728 path insertion
    for ``/api/v1/mcp`` so MCP clients probing either the root or subpath
    well-known URI receive the identical resource and authorization server metadata.
    """
    return _build_protected_resource_metadata(request)


@discovery_router.get(
    "/.well-known/oauth-authorization-server",
    tags=["oauth-mcp"],
    summary="RFC 8414 OAuth 2.1 Authorization Server Metadata",
)
async def well_known_authorization_server(request: Request) -> OAuthMetadataResponse:
    """Publish RFC 8414 OAuth 2.1 Authorization Server Metadata at the standard well-known URL.

    Public unauthenticated discovery document read by OAuth 2.1 and MCP clients
    to locate the human browser consent screen (``/oauth-godkjenn/``), the PKCE
    S256 token endpoint (``/api/v1/oauth/token``), and RFC 7591 dynamic client
    registration (``/api/v1/oauth/register``).
    """
    return _build_oauth_metadata(request)


@discovery_router.get(
    "/.well-known/oauth-authorization-server/api/v1/mcp",
    tags=["oauth-mcp"],
    summary="RFC 8414 Authorization Server Metadata (subpath variant)",
)
async def well_known_authorization_server_mcp(request: Request) -> OAuthMetadataResponse:
    """Publish RFC 8414 Authorization Server Metadata at the path-inserted MCP subpath URL.

    Public unauthenticated alias of ``/.well-known/oauth-authorization-server``
    for MCP clients that apply RFC 8414 path insertion relative to ``/api/v1/mcp``.
    """
    return _build_oauth_metadata(request)


@discovery_router.get(
    "/authorize",
    tags=["oauth-mcp"],
    summary="Redirect OAuth 2.1 / MCP /authorize requests to consent screen",
    status_code=status.HTTP_302_FOUND,
)
async def authorize_redirect(request: Request) -> RedirectResponse:
    """Redirect legacy or fallback ``GET /authorize`` browser requests to ``/oauth-godkjenn/``.

    MCP 2025-03-26 clients that fall back to the default ``/authorize`` path on
    the API origin are redirected straight to the configured Myntos frontend
    consent screen (``/oauth-godkjenn/``) with their OAuth query parameters intact,
    rather than hitting a raw API 404. Target host comes strictly from settings.
    """
    frontend = get_settings().frontend_base_url.rstrip("/")
    query = request.url.query
    target = f"{frontend}/oauth-godkjenn/?{query}" if query else f"{frontend}/oauth-godkjenn/"
    return RedirectResponse(
        url=target,
        status_code=status.HTTP_302_FOUND,
        headers={"Cross-Origin-Opener-Policy": "same-origin-allow-popups"},
    )


# --- OAuth 2.1 endpoints ------------------------------------------------------


@router.get(
    "/oauth/metadata",
    tags=["oauth-mcp"],
    summary="RFC 8414 OAuth 2.1 + MCP server metadata",
    openapi_extra=NO_KEY_NEEDED,
)
async def oauth_metadata(request: Request) -> OAuthMetadataResponse:
    """Publish RFC 8414 OAuth 2.1 authorization server metadata and Remote MCP endpoint URL.

    Public discovery document requiring no authentication. Advertises mandatory
    PKCE ``S256`` (``plain`` is forbidden), public-client authentication
    (``none``), RFC 7591 dynamic client registration (``/api/v1/oauth/register``),
    supported Myntos scopes (``read``, ``write``, ``post``), the human browser
    consent screen URL (``/oauth-godkjenn/``), and the Streamable HTTP Remote
    MCP server endpoint (``/api/v1/mcp``).
    """
    return _build_oauth_metadata(request)


@router.post(
    "/oauth/register",
    status_code=status.HTTP_201_CREATED,
    response_model=DynamicOAuthClientRegistrationResponse,
    tags=["oauth-mcp"],
    summary="RFC 7591 Dynamic Client Registration for public PKCE MCP clients",
)
async def oauth_register_dynamic_client(request: Request, db: DbSession) -> Response:
    """Register a public OAuth 2.1 + PKCE client dynamically per RFC 7591 for MCP clients.

    Called automatically by remote MCP clients (such as Claude, Claude Code, and
    Cursor) when connecting to ``/api/v1/mcp`` without a pre-registered client ID.
    Rate-limited per IP, strictly restricted to public PKCE clients
    (``token_endpoint_auth_method="none"``) with validated ``https://`` or RFC 8252
    loopback redirect URIs, and grants zero access until a signed-in human approves
    a specific company on ``/oauth-godkjenn/``.
    """
    rate_limit.check_oauth_dcr_rate_limit(request)
    try:
        raw_body = await request.json()
    except (ValueError, UnicodeDecodeError):
        return _oauth_error_response(
            status_code=status.HTTP_400_BAD_REQUEST,
            oauth_error="invalid_client_metadata",
            code="invalid_oauth_request",
            detail="forespørselen må være et gyldig JSON-objekt",
        )
    if not isinstance(raw_body, dict):
        return _oauth_error_response(
            status_code=status.HTTP_400_BAD_REQUEST,
            oauth_error="invalid_client_metadata",
            code="invalid_oauth_request",
            detail="forespørselen må være et gyldig JSON-objekt",
        )
    try:
        payload = DynamicOAuthClientRegistrationRequest.model_validate(raw_body)
    except ValidationError:
        return _oauth_error_response(
            status_code=status.HTTP_400_BAD_REQUEST,
            oauth_error="invalid_client_metadata",
            code="invalid_oauth_request",
            detail="oppgi minst en gyldig redirect_uri",
        )
    try:
        row = await oauth_mcp.register_dynamic_oauth_client(
            db,
            client_name=payload.client_name,
            redirect_uris=payload.redirect_uris,
            grant_types=payload.grant_types,
            response_types=payload.response_types,
            token_endpoint_auth_method=payload.token_endpoint_auth_method,
        )
    except InvalidOAuthRequestError as exc:
        is_redir = "redirect_uri" in str(exc).lower()
        return _oauth_error_response(
            status_code=status.HTTP_400_BAD_REQUEST,
            oauth_error="invalid_redirect_uri" if is_redir else "invalid_client_metadata",
            code=error_code(type(exc)),
            detail="oppgi minst en gyldig redirect_uri" if is_redir else "ugyldige klientmetadata",
        )

    body = DynamicOAuthClientRegistrationResponse(
        client_id=row.client_id,
        client_name=row.name,
        redirect_uris=oauth_mcp.parse_redirect_uris(row),
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        token_endpoint_auth_method="none",  # noqa: S106 - OAuth public client auth method
        client_id_issued_at=int(as_utc(row.created_at).timestamp()),
    )
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content=body.model_dump(mode="json"),
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


@router.get(
    "/oauth/clients",
    tags=["oauth-mcp"],
    summary="List caller's registered OAuth 2.1 clients",
)
async def oauth_list_clients(user: CurrentUser, db: DbSession) -> list[OAuthClientResponse]:
    """List every active OAuth 2.1 public client registered by the signed-in developer.

    Browser sessions only; closed to API keys (rule 5: access management is human-only).
    """
    rows = await oauth_mcp.list_oauth_clients(db, user)
    return [
        OAuthClientResponse(
            client_id=row.client_id,
            name=row.name,
            redirect_uris=oauth_mcp.parse_redirect_uris(row),
            created_at=as_utc(row.created_at),
        )
        for row in rows
    ]


@router.post(
    "/oauth/clients",
    status_code=status.HTTP_201_CREATED,
    tags=["oauth-mcp"],
    summary="Register a public OAuth 2.1 + PKCE client",
)
async def oauth_create_client(
    payload: CreateOAuthClientRequest,
    user: CurrentUser,
    db: DbSession,
) -> OAuthClientResponse:
    """Register a public OAuth 2.1 client with exact allowed redirect URIs.

    Accepts ``https://`` redirect URIs and RFC 8252 loopback URIs
    (``http://localhost`` / ``http://127.0.0.1``) without fragments. Browser
    sessions only; closed to API keys.
    """
    row = await oauth_mcp.register_oauth_client(
        db,
        user,
        name=payload.name,
        redirect_uris=payload.redirect_uris,
    )
    return OAuthClientResponse(
        client_id=row.client_id,
        name=row.name,
        redirect_uris=oauth_mcp.parse_redirect_uris(row),
        created_at=as_utc(row.created_at),
    )


@router.delete(
    "/oauth/clients/{client_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["oauth-mcp"],
    summary="Revoke a registered OAuth 2.1 client",
)
async def oauth_delete_client(
    client_id: str,
    user: CurrentUser,
    db: DbSession,
) -> None:
    """Revoke an OAuth 2.1 client owned by the signed-in developer.

    Returns 404 ``oauth_client_not_found`` for an unknown or another user's client.
    Browser sessions only; closed to API keys.
    """
    await oauth_mcp.revoke_oauth_client(db, user, client_id=client_id)


@router.get(
    "/oauth/authorize/info",
    tags=["oauth-mcp"],
    summary="Verify OAuth 2.1 client and registered redirect_uri before consent",
)
async def oauth_authorize_info(
    user: CurrentUser,
    db: DbSession,
    client_id: str = Query(min_length=1, max_length=64),
    redirect_uri: str = Query(min_length=1, max_length=512),
) -> OAuthAuthorizeClientInfoResponse:
    """Verify ``client_id`` and exact ``redirect_uri`` before rendering ``/oauth-godkjenn/``.

    OAuth 2.1 §4.1.2.1 prohibits redirecting back to an unverified ``redirect_uri``
    (including when the user clicks Cancel). Returns the registered client's
    display name and canonical ``redirect_uri``, or 400/404 when invalid.
    Browser sessions only; closed to API keys.
    """
    _ = user
    client, canonical_uri = await oauth_mcp.verify_oauth_authorize_client(
        db,
        client_id=client_id,
        redirect_uri=redirect_uri,
    )
    return OAuthAuthorizeClientInfoResponse(
        client_id=client.client_id,
        client_name=client.name,
        redirect_uri=canonical_uri,
    )


@router.post(
    "/oauth/authorize",
    tags=["oauth-mcp"],
    summary="Approve OAuth 2.1 + PKCE authorization and issue code",
)
async def oauth_authorize(
    payload: OAuthAuthorizeRequest,
    user: CurrentUser,
    db: DbSession,
) -> OAuthAuthorizeResponse:
    """Confirm human consent on ``/oauth-godkjenn/`` and mint a 5-minute OAuth 2.1 auth code.

    Binds the authorization code to the chosen ``company_id``, exact ``redirect_uri``,
    ``scopes``, optional ``approval_scopes``, and mandatory PKCE ``S256``
    ``code_challenge``. Browser sessions only; closed to API keys.
    """
    issued = await oauth_mcp.authorize_oauth(
        db,
        user,
        client_id=payload.client_id,
        company_id=payload.company_id,
        redirect_uri=payload.redirect_uri,
        scopes=payload.scopes,
        approval_scopes=payload.approval_scopes,
        code_challenge=payload.code_challenge,
        code_challenge_method=payload.code_challenge_method,
    )
    return OAuthAuthorizeResponse(
        code=issued.code,
        redirect_uri=issued.redirect_uri,
        state=payload.state,
        company_id=issued.company_id,
        scopes=issued.scopes,
        approval_scopes=issued.approval_scopes,
        expires_at=as_utc(issued.expires_at),
    )


async def _parse_oauth_token_request(request: Request) -> OAuthTokenRequest | JSONResponse:
    """Parse OAuth 2.1 token parameters from ``application/x-www-form-urlencoded`` or JSON."""
    content_type = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    data: dict[str, Any]
    if content_type == "application/x-www-form-urlencoded":
        raw_bytes = await request.body()
        try:
            raw_text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            return _oauth_error_response(
                status_code=status.HTTP_400_BAD_REQUEST,
                oauth_error="invalid_request",
                code="invalid_oauth_request",
                detail="ugyldig UTF-8 i token-forespørselen",
            )
        data = dict(parse_qsl(raw_text, keep_blank_values=False))
    else:
        try:
            parsed_json = await request.json()
        except (ValueError, UnicodeDecodeError):
            return _oauth_error_response(
                status_code=status.HTTP_400_BAD_REQUEST,
                oauth_error="invalid_request",
                code="invalid_oauth_request",
                detail="token-forespørselen må sendes som form-urlencoded eller JSON",
            )
        if not isinstance(parsed_json, dict):
            return _oauth_error_response(
                status_code=status.HTTP_400_BAD_REQUEST,
                oauth_error="invalid_request",
                code="invalid_oauth_request",
                detail="token-forespørselen må sendes som form-urlencoded eller JSON",
            )
        data = dict(parsed_json)

    if not data.get("client_id"):
        basic_client_id = _basic_auth_client_id(request)
        if basic_client_id:
            data["client_id"] = basic_client_id

    grant_type = data.get("grant_type")
    if not grant_type:
        return _oauth_error_response(
            status_code=status.HTTP_400_BAD_REQUEST,
            oauth_error="invalid_request",
            code="invalid_oauth_request",
            detail="grant_type mangler",
        )
    if grant_type not in {"authorization_code", "refresh_token"}:
        return _oauth_error_response(
            status_code=status.HTTP_400_BAD_REQUEST,
            oauth_error="unsupported_grant_type",
            code="invalid_oauth_request",
            detail="støttede grant_types er authorization_code og refresh_token",
        )

    try:
        return OAuthTokenRequest.model_validate(data)
    except ValidationError:
        return _oauth_error_response(
            status_code=status.HTTP_400_BAD_REQUEST,
            oauth_error="invalid_request",
            code="invalid_oauth_request",
            detail="ugyldige parametere i token-forespørselen",
        )


@router.post(
    "/oauth/token",
    response_model=OAuthTokenResponse,
    tags=["oauth-mcp"],
    summary="Exchange OAuth 2.1 PKCE code or rotate refresh token",
)
async def oauth_token(
    request: Request,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
) -> Response:
    """Exchange a PKCE S256 authorization code or refresh token for Myntos tokens.

    Accepts both standard OAuth 2.1 ``application/x-www-form-urlencoded`` bodies
    (RFC 6749 §4.1.3, used by Claude and MCP SDKs) and ``application/json``:

    - ``grant_type="authorization_code"``: verifies ``code_verifier`` against
      ``code_challenge`` (S256), consumes the code atomically, and mints a real
      company-pinned Myntos :class:`AgentKey` with rotating ``myntos_at_…`` and
      ``myntos_rt_…`` tokens obeying every Myntos agent rule.
    - ``grant_type="refresh_token"``: rotates the refresh token chain via
      :func:`myntos.auth.agent_keys.refresh`, stopping the key on reuse detection.
    """
    parsed = await _parse_oauth_token_request(request)
    if isinstance(parsed, JSONResponse):
        return parsed
    payload = parsed

    ua = request.headers.get("user-agent")
    try:
        _validate_resource_indicator(payload.resource, _trusted_api_base(request))
        if payload.grant_type == "authorization_code":
            if not (
                payload.client_id
                and payload.code
                and payload.redirect_uri
                and payload.code_verifier
            ):
                raise InvalidOAuthRequestError(
                    "client_id, code, redirect_uri og code_verifier kreves for authorization_code"
                )
            pair = await oauth_mcp.exchange_oauth_code(
                db,
                client_id=payload.client_id,
                code=payload.code,
                redirect_uri=payload.redirect_uri,
                code_verifier=payload.code_verifier,
                client_ua=ua,
            )
            # Notify the account owner whenever an OAuth authorization code is
            # exchanged for a live agent key pair, matching POST /agent/token.
            if post.configured:
                background.add_task(
                    _send_quietly,
                    post,
                    key_first_used_mail(
                        to=pair.person.email,
                        full_name=pair.person.full_name,
                        key_name=pair.key.name,
                        company_name=pair.company.name,
                        client=agent_keys.client_name(ua or pair.key.last_used_client),
                        url=_tilgang_url(),
                        language=normalize_language(pair.person.preferred_language),
                    ),
                )
        else:
            if not payload.refresh_token:
                raise InvalidOAuthRequestError("refresh_token mangler")
            await oauth_mcp.verify_oauth_refresh_client(
                db,
                refresh_token=payload.refresh_token,
                client_id=payload.client_id,
            )
            outcome = await agent_keys.refresh(db, payload.refresh_token.strip(), client=ua)
            if isinstance(outcome, agent_keys.StoppedForReuse):
                await db.commit()
                if post.configured:
                    await post.send(
                        key_stopped_mail(
                            to=outcome.person.email,
                            full_name=outcome.person.full_name,
                            key_name=outcome.key.name,
                            company_name=outcome.company.name,
                            reason=AgentKeyStop.REUSE,
                            url=_tilgang_url(),
                            language=normalize_language(outcome.person.preferred_language),
                        )
                    )
                raise agent_keys.reused_error()
            pair = outcome
    except (InvalidAuthCodeError, InvalidPkceVerifierError, InvalidGrantError) as exc:
        msg = (
            "ugyldig PKCE code_verifier"
            if isinstance(exc, InvalidPkceVerifierError)
            else "autorisasjonskoden er ugyldig, utløpt eller allerede brukt"
        )
        return _oauth_error_response(
            status_code=400, oauth_error="invalid_grant", code=error_code(type(exc)), detail=msg
        )
    except OAuthClientNotFoundError as exc:
        return _oauth_error_response(
            status_code=400,
            oauth_error="invalid_client",
            code=error_code(type(exc)),
            detail="ukjent eller tilbakekalt OAuth-klient",
        )
    except InvalidOAuthRequestError as exc:
        is_target = "resource-parameter" in str(exc)
        return _oauth_error_response(
            status_code=400,
            oauth_error="invalid_target" if is_target else "invalid_request",
            code=error_code(type(exc)),
            detail="ugyldig resource-parameter" if is_target else "ugyldig OAuth-forespørsel",
        )

    body = OAuthTokenResponse(
        access_token=pair.access_token,
        expires_in=_seconds_until(pair.access_expires_at),
        refresh_token=pair.refresh_token,
        refresh_token_expires_in=_seconds_until(pair.refresh_expires_at),
        scope=pair.key.scopes,
        approval_scope=pair.key.approval_scopes,
        company_id=pair.company.id,
        company_name=pair.company.name,
    )
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=body.model_dump(mode="json"),
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


# --- Streamable HTTP Remote MCP Server (JSON-RPC 2.0) -------------------------


_MCP_REFUSAL_CODES = frozenset(
    {
        "company_scope_violation",
        "company_not_found",
        "permission_denied",
        "missing_scope",
        "scope_denied",
        "approval_required",
        "two_factor_required",
    }
)


def _extract_mcp_error_code(reply: dict[str, Any] | None) -> str | None:
    """Return the tool error code from a JSON-RPC tools/call error payload, if any."""
    if not isinstance(reply, dict):
        return None
    result = reply.get("result")
    if not isinstance(result, dict) or not result.get("isError"):
        return None
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        code_val = structured.get("error") or structured.get("code")
        if isinstance(code_val, str) and code_val:
            return code_val
    content = result.get("content")
    if not isinstance(content, list) or not content:
        return None
    text = content[0].get("text") if isinstance(content[0], dict) else None
    if not isinstance(text, str):
        return None
    try:
        parsed = json.loads(text)
    except ValueError:
        return None
    if isinstance(parsed, dict):
        code_val = parsed.get("error") or parsed.get("code")
        if isinstance(code_val, str) and code_val:
            return code_val
    return None


def _mcp_token_error(
    request: Request, exc: InvalidAgentTokenError | NotAnAccessTokenError
) -> JSONResponse:
    code = error_code(type(exc))
    raw = (
        "dette er ikke en tilgangsnøkkel. Send tilgangsnøkkelen (myntos_at_) i Authorization."
        if isinstance(exc, NotAnAccessTokenError)
        else "tilgangsnøkkelen er ukjent eller utløpt."
    )
    detail = translate_error_detail(code, raw, language=current_language())
    headers = {"WWW-Authenticate": _mcp_www_authenticate(request, error="invalid_token")}
    return JSONResponse(status_code=401, content={"detail": detail, "code": code}, headers=headers)


@router.get(
    "/mcp",
    tags=["oauth-mcp"],
    summary="Streamable HTTP Remote MCP auth discovery / GET handler",
)
async def mcp_stream_endpoint(request: Request, db: DbSession) -> Response:
    """Handle ``GET /api/v1/mcp`` probes from Streamable HTTP MCP clients.

    Unauthenticated or expired-token requests receive ``401 Unauthorized`` with
    an RFC 9728 ``WWW-Authenticate: Bearer resource_metadata="…"`` header so MCP
    clients automatically discover OAuth metadata. Authenticated callers receive
    ``405 Method Not Allowed`` (``Allow: POST``) per the Streamable HTTP spec,
    indicating that Myntos runs a stateless JSON-RPC POST transport without a
    persistent server-initiated SSE stream.
    """
    token = _bearer_token(request)
    if token is None or not agent_keys.is_agent_credential(token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="MCP-endepunktet krever Authorization: Bearer myntos_at_…",
            headers={"WWW-Authenticate": _mcp_www_authenticate(request)},
        )
    try:
        await agent_keys.resolve_access_token(db, token)
    except (InvalidAgentTokenError, NotAnAccessTokenError) as exc:
        return _mcp_token_error(request, exc)
    detail = translate_error_detail(
        "method_not_allowed",
        "MCP-endepunktet bruker POST med JSON-RPC 2.0 og tilbyr ikke GET-SSE-strøm.",
        language=current_language(),
    )
    return JSONResponse(
        status_code=status.HTTP_405_METHOD_NOT_ALLOWED,
        content={"detail": detail, "code": "method_not_allowed"},
        headers={"Allow": "POST"},
    )


@router.post(
    "/mcp",
    tags=["oauth-mcp"],
    summary="Streamable HTTP Remote MCP JSON-RPC 2.0 endpoint",
)
async def mcp_endpoint(request: Request, db: DbSession, post: OutgoingMail) -> Response:
    """Streamable HTTP Remote Model Context Protocol (MCP) JSON-RPC 2.0 server.

    Authenticates callers using ``Authorization: Bearer myntos_at_…`` (minted
    either through OAuth 2.1 + PKCE or ``POST /api/v1/agent/token``). Supports
    ``initialize``, ``notifications/initialized``, ``ping``, ``tools/list``, and
    ``tools/call`` exposing 7 company-scoped accounting tools:

    - ``get_company_overview``
    - ``list_vouchers``
    - ``get_resultat_balanse``
    - ``list_invoices``
    - ``list_deadlines``
    - ``search_kontohjelp``
    - ``create_invoice_draft``

    Every call is pinned strictly to the Bearer token's ``company_id`` and obeys
    role permissions, rate limits, rule 5, and approval-gate constraints.
    """
    token = _bearer_token(request)
    if token is None or not agent_keys.is_agent_credential(token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="MCP-endepunktet krever Authorization: Bearer myntos_at_…",
            headers={"WWW-Authenticate": _mcp_www_authenticate(request)},
        )
    try:
        access = await agent_keys.resolve_access_token(db, token)
    except (InvalidAgentTokenError, NotAnAccessTokenError) as exc:
        return _mcp_token_error(request, exc)
    db.info[agent_keys.AGENT_KEY_INFO] = access.key.id
    # Enforce per-company mandatory 2FA policy on Remote MCP too (SEC-02).
    company, _ = await ledger_service.get_company_for_user(
        db, company_id=access.key.company_id, user_id=access.user.id
    )
    await passkeys.assert_company_2fa_satisfied(db, company, access.user)

    try:
        body = await request.json()
    except (ValueError, UnicodeDecodeError):
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "Parse error"},
            },
        )
    if not isinstance(body, dict):
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Invalid Request"},
            },
        )

    rate = agent_keys.check_rate_limit(access.key.id)
    request.state.rate_limit = rate
    reply = await oauth_mcp.handle_mcp_jsonrpc(db, payload=body, access=access, rate_limit=rate)
    if reply is None:
        return Response(status_code=status.HTTP_202_ACCEPTED)
    err_code = _extract_mcp_error_code(reply)
    if (
        err_code in _MCP_REFUSAL_CODES
        and agent_keys.count_refusal(access.key.id)
        and access.key.revoked_at is None
    ):
        agent_keys.stop_key(access.key, AgentKeyStop.REFUSALS)
        await db.commit()
        if post.configured:
            await _send_quietly(
                post,
                key_stopped_mail(
                    to=access.user.email,
                    full_name=access.user.full_name,
                    key_name=access.key.name,
                    company_name=access.company_name,
                    reason=AgentKeyStop.REFUSALS,
                    url=_tilgang_url(),
                    language=normalize_language(access.user.preferred_language),
                ),
            )
    return JSONResponse(status_code=status.HTTP_200_OK, content=reply)


# --- Developer Sandbox Companies (browser human-only) -------------------------


def _sandbox_response(row: oauth_mcp.SandboxSummary) -> SandboxCompanyResponse:
    return SandboxCompanyResponse(
        company_id=row.company_id,
        name=row.name,
        orgnr=row.orgnr,
        template=row.template,
        agent_access_enabled=row.agent_access_enabled,
        created_at=row.created_at,
        last_reset_at=row.last_reset_at,
    )


@router.get(
    "/sandbox",
    tags=["oauth-mcp"],
    summary="List caller's developer sandbox companies",
)
async def sandbox_list(user: CurrentUser, db: DbSession) -> list[SandboxCompanyResponse]:
    """List isolated synthetic developer sandbox companies belonging to the caller.

    Browser sessions only; closed to API keys.
    """
    rows = await oauth_mcp.list_sandbox_companies(db, user)
    return [_sandbox_response(row) for row in rows]


@router.post(
    "/sandbox",
    status_code=status.HTTP_201_CREATED,
    tags=["oauth-mcp"],
    summary="Create a pre-seeded developer sandbox company",
)
async def sandbox_create(
    payload: CreateSandboxRequest,
    user: CurrentUser,
    db: DbSession,
) -> SandboxCompanyResponse:
    """Create a real, isolated synthetic Norwegian AS sandbox company for API/MCP testing.

    Pre-populates starter NS 4102 kontoplan, VAT codes, synthetic 999xxxxxx org.nr.,
    3 customers/suppliers, 2 products, 5 posted cash-flow vouchers, and 2 invoice
    drafts, with API/agent access enabled. Browser sessions only; closed to API keys.
    """
    created = await oauth_mcp.create_sandbox_company(
        db,
        user,
        name=payload.name,
        template=payload.template,
    )
    return _sandbox_response(created)


@router.post(
    "/sandbox/{company_id}/nullstill",
    tags=["oauth-mcp"],
    summary="Reset a developer sandbox company to clean demo data",
)
async def sandbox_reset(
    company_id: int,
    user: CurrentUser,
    db: DbSession,
) -> SandboxCompanyResponse:
    """Wipe transactional data in a sandbox company and re-seed deterministic demo data.

    Only companies marked in ``sandbox_company`` can be reset; real bookkeeping
    companies always answer 404 ``sandbox_not_found``. Browser sessions only.
    """
    refreshed = await oauth_mcp.reset_sandbox_company(db, user, company_id=company_id)
    return _sandbox_response(refreshed)


@router.delete(
    "/sandbox/{company_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["oauth-mcp"],
    summary="Delete a developer sandbox company",
)
async def sandbox_delete(
    company_id: int,
    user: CurrentUser,
    db: DbSession,
) -> None:
    """Permanently delete a synthetic developer sandbox company and its demo data.

    Only companies marked in ``sandbox_company`` owned by the caller can be
    deleted here; real companies always answer 404 ``sandbox_not_found``.
    Browser sessions only; closed to API keys.
    """
    await oauth_mcp.delete_sandbox_company(db, user, company_id=company_id)

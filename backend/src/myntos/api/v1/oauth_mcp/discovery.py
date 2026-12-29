"""Root-level OAuth 2.1 / MCP well-known discovery routes and shared HTTP helpers."""

from __future__ import annotations

import base64
import binascii
from datetime import datetime
from urllib.parse import unquote_plus, urlparse

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse

from myntos import ext
from myntos.auth.oauth_mcp import InvalidOAuthRequestError
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.core.error_messages_en import translate_error_detail
from myntos.core.i18n import current_language

from .schemas import OAuthMetadataResponse, OAuthProtectedResourceMetadataResponse

discovery_router = APIRouter()


def _seconds_until(moment: datetime) -> int:
    return max(0, int((as_utc(moment) - utc_now()).total_seconds()))


def _tilgang_url() -> str:
    return get_settings().frontend_base_url.rstrip("/") + "/organisasjon/#tilgang"


def _trusted_api_base(request: Request) -> str:
    """Return a canonical API origin, ignoring forged Host headers in production."""
    settings = get_settings()
    raw_base = str(request.base_url).rstrip("/")
    frontend = settings.frontend_base_url.rstrip("/")
    explicit_api = (getattr(settings, "public_api_base_url", None) or "").strip().rstrip("/")
    try:
        parsed_raw = urlparse(raw_base)
        req_host = (parsed_raw.hostname or "").lower()
    except ValueError:
        return explicit_api or frontend
    parsed_frontend = urlparse(frontend)
    frontend_host = (parsed_frontend.hostname or "").lower()
    trusted_origins: list[str] = [frontend, *settings.all_cors_origins]
    if explicit_api:
        trusted_origins.append(explicit_api)
    brand_api = (ext.brand().public_api_url or "").strip().rstrip("/")
    if brand_api:
        trusted_origins.append(brand_api)
    trusted_hosts = {
        (urlparse(origin).hostname or "").lower()
        for origin in trusted_origins
        if origin and origin != "*"
    }
    if frontend_host and frontend_host not in {"localhost", "127.0.0.1", "::1"}:
        trusted_hosts.add(f"api.{frontend_host}")
    if settings.environment != "production" or (req_host and req_host in trusted_hosts):
        # Behind Caddy TLS termination, uvicorn may run without --proxy-headers,
        # leaving request.base_url with scheme="http". Upgrade trusted non-loopback
        # HTTPS origins (and strip any forged non-default ports in production) so
        # RFC 8414 / RFC 9728 metadata never advertises http:// or arbitrary ports.
        forwarded_proto = (
            (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        )
        host_for_url = f"[{req_host}]" if ":" in req_host else req_host
        if req_host not in {"localhost", "127.0.0.1", "::1"} and (
            (
                parsed_raw.scheme == "http"
                and (
                    forwarded_proto == "https"
                    or (settings.environment == "production" and parsed_frontend.scheme == "https")
                )
            )
            or (settings.environment == "production" and parsed_raw.scheme == "https")
        ):
            return f"https://{host_for_url}"
        return raw_base
    return explicit_api or frontend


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
    """Return an OAuth 2.1 / RFC 6749 error JSON carrying ``detail`` + ``code`` too."""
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
    # RFC 8707 §2 forbids fragment components; also reject query/params/userinfo
    # (including empty trailing '?', ';', or '#' delimiters).
    if "#" in cleaned or "?" in cleaned or ";" in cleaned:
        raise InvalidOAuthRequestError(
            "ugyldig resource-parameter: peker ikke mot denne MCP-serveren"
        )
    try:
        parsed = urlparse(cleaned)
        _ = parsed.hostname
        _ = parsed.port
    except ValueError as err:
        raise InvalidOAuthRequestError(
            "ugyldig resource-parameter: peker ikke mot denne MCP-serveren"
        ) from err
    api_parsed = urlparse(api_base.rstrip("/"))
    if (
        parsed.fragment
        or parsed.query
        or parsed.params
        or parsed.username is not None
        or parsed.password is not None
        or parsed.scheme.lower() != api_parsed.scheme.lower()
        or (parsed.netloc or "").lower() != (api_parsed.netloc or "").lower()
    ):
        raise InvalidOAuthRequestError(
            "ugyldig resource-parameter: peker ikke mot denne MCP-serveren"
        )
    allowed_paths = {"", "/api/v1/mcp"}
    if parsed.path.rstrip("/") not in allowed_paths:
        raise InvalidOAuthRequestError(
            "ugyldig resource-parameter: peker ikke mot denne MCP-serveren"
        )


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
        authorization_response_iss_parameter_supported=True,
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
    (such as ChatGPT, Claude, Gemini, and Cursor) after receiving a 401 Bearer
    challenge from ``/api/v1/mcp``. Points clients to the authorization server
    issuer and supported scopes (``read``, ``write``, ``post``).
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
    (ChatGPT, Claude, Gemini, Codex, Cursor) to locate the human browser consent
    screen (``/oauth-godkjenn/``), the PKCE S256 token endpoint
    (``/api/v1/oauth/token``), RFC 7591 dynamic client registration
    (``/api/v1/oauth/register``), and RFC 9207 issuer identification
    (``authorization_response_iss_parameter_supported=true``).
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
    "/.well-known/openid-configuration",
    tags=["oauth-mcp"],
    summary="OpenID / OAuth 2.1 discovery metadata alias for MCP clients",
)
async def well_known_openid_configuration(request: Request) -> OAuthMetadataResponse:
    """Publish OAuth 2.1 Authorization Server Metadata at ``/.well-known/openid-configuration``.

    Public unauthenticated fallback for MCP hosts and OAuth clients (including
    ChatGPT connectors and OIDC-oriented SDKs) that probe OpenID Connect
    discovery before or alongside RFC 8414 ``oauth-authorization-server``.
    """
    return _build_oauth_metadata(request)


@discovery_router.get(
    "/.well-known/openai-apps-challenge",
    tags=["oauth-mcp"],
    summary="Plain-text domain verification challenge for ChatGPT App Directory",
    response_class=PlainTextResponse,
)
async def well_known_openai_apps_challenge() -> PlainTextResponse:
    """Serve the configured plain-text domain verification token for OpenAI's App Directory.

    Returns ``200 OK`` with ``text/plain`` when ``OPENAI_APPS_CHALLENGE_TOKEN``
    is configured for this deployment, or ``404 Not Found`` when unset.
    """
    token = get_settings().openai_apps_challenge_token
    if not token:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="openai-apps-challenge er ikke konfigurert",
        )
    return PlainTextResponse(
        content=token,
        media_type="text/plain",
        headers={"Cache-Control": "no-store"},
    )


@discovery_router.get(
    "/authorize",
    tags=["oauth-mcp"],
    summary="Redirect OAuth 2.1 / MCP /authorize requests to consent screen",
    status_code=status.HTTP_302_FOUND,
)
async def authorize_redirect(request: Request) -> RedirectResponse:
    """Redirect legacy or fallback ``GET /authorize`` browser requests to ``/oauth-godkjenn/``.

    MCP 2025-03-26 clients that fall back to the default ``/authorize`` path on
    the API origin are redirected straight to the configured frontend consent
    screen (``/oauth-godkjenn/``) with their OAuth query parameters intact,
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

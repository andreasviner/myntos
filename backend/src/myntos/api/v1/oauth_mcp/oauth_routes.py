"""OAuth 2.1 + PKCE (S256) client registration, consent, and token exchange routes."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qsl

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from myntos.api.deps import NO_KEY_NEEDED, CurrentSession, CurrentUser, DbSession, OutgoingMail
from myntos.api.errors import error_code
from myntos.api.v1.auth.helpers import send_mail_quietly as _send_quietly
from myntos.auth import agent_keys, oauth_mcp, rate_limit
from myntos.auth.oauth_mcp import (
    InvalidAuthCodeError,
    InvalidOAuthRequestError,
    InvalidPkceVerifierError,
    OAuthClientNotFoundError,
)
from myntos.core.clock import as_utc
from myntos.core.i18n import normalize_language
from myntos.domain.identity.agent_key_mail import key_first_used_mail, key_stopped_mail
from myntos.domain.identity.errors import (
    AgentKeyStoppedError,
    InvalidGrantError,
    RefreshTokenReusedError,
)
from myntos.domain.identity.models import AgentKeyStop

from .discovery import (
    _basic_auth_client_id,
    _build_oauth_metadata,
    _oauth_error_response,
    _seconds_until,
    _tilgang_url,
    _trusted_api_base,
    _validate_resource_indicator,
)
from .schemas import (
    CreateOAuthClientRequest,
    DynamicOAuthClientRegistrationRequest,
    DynamicOAuthClientRegistrationResponse,
    OAuthAuthorizeClientInfoResponse,
    OAuthAuthorizeRequest,
    OAuthAuthorizeResponse,
    OAuthClientResponse,
    OAuthMetadataResponse,
    OAuthTokenRequest,
    OAuthTokenResponse,
)

router = APIRouter()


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
    RFC 9207 authorization response issuer identification
    (``authorization_response_iss_parameter_supported=true``), supported scopes
    (``read``, ``write``, ``post``), the human browser consent screen URL
    (``/oauth-godkjenn/``), and the Streamable HTTP Remote MCP server endpoint
    (``/api/v1/mcp``).
    """
    return _build_oauth_metadata(request)


@router.post(
    "/oauth/register",
    status_code=status.HTTP_201_CREATED,
    response_model=DynamicOAuthClientRegistrationResponse,
    tags=["oauth-mcp"],
    summary="RFC 7591 Dynamic Client Registration for public PKCE MCP clients",
    dependencies=[Depends(rate_limit.check_oauth_dcr_rate_limit)],
)
async def oauth_register_dynamic_client(request: Request, db: DbSession) -> Response:
    """Register a public OAuth 2.1 + PKCE client dynamically per RFC 7591 for MCP clients.

    Called automatically by remote MCP clients (such as ChatGPT, Claude, Gemini,
    Claude Code, and Cursor) when connecting to ``/api/v1/mcp`` without a
    pre-registered client ID. Rate-limited per IP, strictly restricted to public
    PKCE clients (``token_endpoint_auth_method="none"``) with validated
    ``https://`` or RFC 8252 loopback redirect URIs, and grants zero access
    until a signed-in human approves a specific company on ``/oauth-godkjenn/``.
    """
    try:
        raw_body = await request.json()
    except (ValueError, UnicodeDecodeError, RecursionError):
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
    # Commit before returning so an immediate /oauth-godkjenn/ redirect always sees the client_id.
    await db.commit()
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
    body = OAuthClientResponse(
        client_id=row.client_id,
        name=row.name,
        redirect_uris=oauth_mcp.parse_redirect_uris(row),
        created_at=as_utc(row.created_at),
    )
    await db.commit()
    return body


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
    await db.commit()


@router.get(
    "/oauth/authorize/info",
    tags=["oauth-mcp"],
    summary="Verify OAuth 2.1 client and registered redirect_uri before consent",
)
async def oauth_authorize_info(
    request: Request,
    user: CurrentUser,
    db: DbSession,
    client_id: str = Query(min_length=1, max_length=64),
    redirect_uri: str = Query(min_length=1, max_length=512),
) -> OAuthAuthorizeClientInfoResponse:
    """Verify ``client_id`` and exact ``redirect_uri`` before rendering ``/oauth-godkjenn/``.

    OAuth 2.1 §4.1.2.1 prohibits redirecting back to an unverified ``redirect_uri``
    (including when the user clicks Cancel). Returns the registered client's
    display name, canonical ``redirect_uri``, and authorization server ``issuer``
    (for RFC 9207 ``iss`` callback parameters on both approval and cancel), or
    400/404 when invalid. Browser sessions only; closed to API keys.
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
        issuer=_trusted_api_base(request),
    )


@router.post(
    "/oauth/authorize",
    tags=["oauth-mcp"],
    summary="Approve OAuth 2.1 + PKCE authorization and issue code",
)
async def oauth_authorize(
    request: Request,
    payload: OAuthAuthorizeRequest,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
) -> OAuthAuthorizeResponse:
    """Confirm human consent on ``/oauth-godkjenn/`` and mint a 5-minute OAuth 2.1 auth code.

    Binds the authorization code to the chosen ``company_id``, exact ``redirect_uri``,
    ``scopes``, optional ``approval_scopes``, optional RFC 8707 ``resource``
    indicator, and mandatory PKCE ``S256`` ``code_challenge``. Returns the
    canonical authorization server ``issuer`` so ``/oauth-godkjenn/`` can append
    the RFC 9207 ``iss`` parameter to the callback URL. Browser sessions only;
    closed to API keys.
    """
    api_base = _trusted_api_base(request)
    _validate_resource_indicator(payload.resource, api_base)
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
        session=session,
    )
    # Commit before returning so an immediate POST /oauth/token always sees the auth code.
    await db.commit()
    return OAuthAuthorizeResponse(
        code=issued.code,
        redirect_uri=issued.redirect_uri,
        state=payload.state,
        issuer=api_base,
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
        pairs = parse_qsl(raw_text, keep_blank_values=True)
        data = {}
        for key, value in pairs:
            if key in data:
                # RFC 6749 §5.2 / OAuth 2.1 §3.2: parameters MUST NOT appear more than once.
                return _oauth_error_response(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    oauth_error="invalid_request",
                    code="invalid_oauth_request",
                    detail="ugyldige parametere i token-forespørselen",
                )
            data[key] = value
    else:
        try:
            parsed_json = await request.json()
        except (ValueError, UnicodeDecodeError, RecursionError):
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

    basic_client_id = _basic_auth_client_id(request)
    if basic_client_id:
        body_client_id = data.get("client_id")
        if (
            isinstance(body_client_id, str)
            and body_client_id.strip()
            and body_client_id.strip() != basic_client_id
        ):
            return _oauth_error_response(
                status_code=status.HTTP_400_BAD_REQUEST,
                oauth_error="invalid_request",
                code="invalid_oauth_request",
                detail="ugyldige parametere i token-forespørselen",
            )
        if body_client_id is None or (
            isinstance(body_client_id, str) and not body_client_id.strip()
        ):
            data["client_id"] = basic_client_id

    grant_type = data.get("grant_type")
    if grant_type is None or grant_type == "":
        return _oauth_error_response(
            status_code=status.HTTP_400_BAD_REQUEST,
            oauth_error="invalid_request",
            code="invalid_oauth_request",
            detail="grant_type mangler",
        )
    if not isinstance(grant_type, str):
        return _oauth_error_response(
            status_code=status.HTTP_400_BAD_REQUEST,
            oauth_error="invalid_request",
            code="invalid_oauth_request",
            detail="ugyldige parametere i token-forespørselen",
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
    dependencies=[Depends(rate_limit.check_token_endpoint_rate_limit)],
)
async def oauth_token(
    request: Request,
    db: DbSession,
    post: OutgoingMail,
    background: BackgroundTasks,
) -> Response:
    """Exchange a PKCE S256 authorization code or refresh token for rotating tokens.

    Accepts both standard OAuth 2.1 ``application/x-www-form-urlencoded`` bodies
    (RFC 6749 §4.1.3, used by ChatGPT, Claude, Gemini, and MCP SDKs) and
    ``application/json``:

    - ``grant_type="authorization_code"``: verifies ``code_verifier`` against
      ``code_challenge`` (S256), consumes the code atomically, and mints a real
      company-pinned :class:`AgentKey` with rotating ``myntos_at_…`` and
      ``myntos_rt_…`` tokens obeying every agent rule.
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
    except RefreshTokenReusedError as exc:
        return _oauth_error_response(
            status_code=400,
            oauth_error="invalid_grant",
            code=error_code(type(exc)),
            detail=agent_keys.REUSED_REFRESH_ERROR_DETAIL,
        )
    except (
        InvalidAuthCodeError,
        InvalidPkceVerifierError,
        InvalidGrantError,
        AgentKeyStoppedError,
    ) as exc:
        if isinstance(exc, InvalidPkceVerifierError):
            msg = "ugyldig PKCE code_verifier"
        elif isinstance(exc, (InvalidGrantError, AgentKeyStoppedError)):
            msg = "refresh-tokenet er ugyldig, utløpt eller nøkkelen er stoppet"
        else:
            msg = "autorisasjonskoden er ugyldig, utløpt eller allerede brukt"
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
    # Commit before returning so immediate POST /api/v1/mcp calls never race with
    # BackgroundTasks (first-use email delivery) waiting before get_session() teardown.
    await db.commit()
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=body.model_dump(mode="json"),
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )

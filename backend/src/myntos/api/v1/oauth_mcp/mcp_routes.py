"""Streamable HTTP Remote MCP JSON-RPC 2.0 endpoint routes."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse

from myntos.api.deps import DbSession, OutgoingMail, Storage, _bearer_token
from myntos.api.errors import error_code
from myntos.auth import agent_keys, oauth_mcp, passkeys
from myntos.core.error_messages_en import translate_error_detail
from myntos.core.i18n import current_language, normalize_language
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.agent_key_mail import key_stopped_mail
from myntos.domain.identity.errors import (
    InvalidAgentTokenError,
    NotAnAccessTokenError,
    TwoFactorRequiredError,
)
from myntos.domain.identity.models import AgentKeyScope, AgentKeyStop
from myntos.domain.ledger import service as ledger_service

from .discovery import _mcp_www_authenticate, _send_quietly, _tilgang_url

router = APIRouter()

# Normal MCP JSON-RPC requests stay capped at 2 MiB; only ``tools/call`` for
# ``upload_to_mottak`` may use the 35 MiB envelope allowed in BodySizeLimitMiddleware.
_MCP_DEFAULT_MAX_BODY_BYTES = 2 * 1024 * 1024
_MCP_LARGE_UPLOAD_TOOL = "upload_to_mottak"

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
    clients (ChatGPT, Claude, Gemini, Cursor) automatically discover OAuth
    metadata. Authenticated callers receive ``405 Method Not Allowed``
    (``Allow: POST``) per the Streamable HTTP spec, indicating a stateless
    JSON-RPC POST transport without a persistent server-initiated SSE stream.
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


def _mcp_too_large_response() -> JSONResponse:
    detail = (
        "The request exceeds 2 MB."
        if current_language() == "en"
        else "forespørselen er større enn 2 MB"
    )
    return JSONResponse(
        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        content={"detail": detail, "code": "request_too_large"},
    )


def _is_mottak_upload_call(body: object) -> bool:
    if not isinstance(body, dict) or body.get("method") != "tools/call":
        return False
    params = body.get("params")
    return isinstance(params, dict) and params.get("name") == _MCP_LARGE_UPLOAD_TOOL


@router.post(
    "/mcp",
    tags=["oauth-mcp"],
    summary="Streamable HTTP Remote MCP JSON-RPC 2.0 endpoint",
)
async def mcp_endpoint(
    request: Request,
    background: BackgroundTasks,
    db: DbSession,
    storage: Storage,
    post: OutgoingMail,
) -> Response:
    """Streamable HTTP Remote Model Context Protocol (MCP) JSON-RPC 2.0 server.

    Authenticates callers using ``Authorization: Bearer myntos_at_…`` (minted
    either through OAuth 2.1 + PKCE or ``POST /api/v1/agent/token``). Supports
    ``initialize``, ``notifications/initialized``, ``ping``, ``tools/list``,
    ``tools/call``, ``resources/list``, and ``resources/read`` (MCP Apps &
    OpenAI Apps SDK inline HTML widget cards).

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
    company, membership = await ledger_service.get_company_for_user(
        db, company_id=access.key.company_id, user_id=access.user.id
    )
    try:
        await passkeys.assert_company_2fa_satisfied(db, company, access.user)
    except TwoFactorRequiredError:
        if agent_keys.count_refusal(access.key.id) and access.key.revoked_at is None:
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
        raise

    # Check the key's per-minute rate limit BEFORE buffering/parsing up to
    # 35 MiB of JSON body so an over-limit key cannot burn RAM/CPU per call.
    rate = agent_keys.check_rate_limit(access.key.id)
    request.state.rate_limit = rate
    if not rate.allowed:
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={
                "jsonrpc": "2.0",
                "id": None,
                "error": {
                    "code": -32029,
                    "message": "For mange forespørsler. Vent litt og prøv igjen.",
                },
            },
        )

    raw_body = await request.body()
    oversized = len(raw_body) > _MCP_DEFAULT_MAX_BODY_BYTES
    if oversized and (
        not has_permission(membership.role, Permission.LEDGER_WRITE)
        or AgentKeyScope.WRITE not in access.key.scope_set
        or _MCP_LARGE_UPLOAD_TOOL.encode("ascii") not in raw_body
    ):
        return _mcp_too_large_response()
    try:
        body = json.loads(raw_body)
    except (ValueError, UnicodeDecodeError, RecursionError):
        if oversized:
            return _mcp_too_large_response()
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "Parse error"},
            },
        )
    if oversized and not _is_mottak_upload_call(body):
        return _mcp_too_large_response()
    if not isinstance(body, dict):
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Invalid Request"},
            },
        )

    reply = await oauth_mcp.handle_mcp_jsonrpc(
        db,
        payload=body,
        access=access,
        rate_limit=rate,
        storage=storage,
        request=request,
        background=background,
    )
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

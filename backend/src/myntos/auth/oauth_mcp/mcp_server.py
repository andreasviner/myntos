"""Streamable HTTP Remote MCP JSON-RPC 2.0 dispatcher."""

from __future__ import annotations

import logging
from decimal import InvalidOperation
from typing import Any

from fastapi import BackgroundTasks, Request
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.auth import agent_keys
from myntos.auth.agent_keys import KeyAccess
from myntos.domain.faktura.errors import FakturaError
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.errors import IdentityError
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import CompanyNotFoundError, LedgerError
from myntos.domain.leverandor.errors import LeverandorError
from myntos.domain.mottak.errors import MottakError
from myntos.domain.mva.errors import MvaError
from myntos.domain.timer.errors import TimerError
from myntos.storage.base import DocumentStorage, StorageError

from .errors import OAuthMcpError
from .mcp_accounting import _call_accounting_mcp_tool, _mcp_tool_err
from .mcp_employee import _call_employee_mcp_tool
from .mcp_tools import MCP_PROTOCOL_VERSION, SUPPORTED_MCP_PROTOCOL_VERSIONS, _tools_for_role
from .mcp_widgets import MCP_APP_MIME_TYPE, list_widget_resources, render_widget_html


def _jsonrpc_ok(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


async def _call_mcp_tool(
    db: AsyncSession,
    *,
    access: KeyAccess,
    tool_name: str,
    arguments: dict[str, Any],
    storage: DocumentStorage | None = None,
    request: Request | None = None,
    background: BackgroundTasks | None = None,
) -> dict[str, Any]:
    # Never let a tool argument break company pinning.
    if "company_id" in arguments and str(arguments["company_id"]) != str(access.key.company_id):
        return _mcp_tool_err(
            "tilgangsnøkkelen er låst til ett selskap og kan ikke hente data for et annet selskap",
            "company_scope_violation",
        )

    try:
        company, membership = await ledger_service.get_company_for_user(
            db, company_id=access.key.company_id, user_id=access.user.id
        )
    except CompanyNotFoundError:
        return _mcp_tool_err("finner ikke selskapet for nøkkelen", "company_not_found")

    accounting_result = await _call_accounting_mcp_tool(
        db,
        access=access,
        company=company,
        membership=membership,
        tool_name=tool_name,
        arguments=arguments,
        storage=storage,
        request=request,
        background=background,
    )
    if accounting_result is not None:
        return accounting_result

    employee_result = await _call_employee_mcp_tool(
        db,
        access=access,
        company=company,
        membership=membership,
        tool_name=tool_name,
        arguments=arguments,
    )
    if employee_result is not None:
        return employee_result

    return _mcp_tool_err(f"ukjent MCP-verktøy: {tool_name}", "unknown_tool")


async def handle_mcp_jsonrpc(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
    access: KeyAccess,
    rate_limit: agent_keys.RateLimitState | None = None,
    storage: DocumentStorage | None = None,
    request: Request | None = None,
    background: BackgroundTasks | None = None,
) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 Remote MCP request authenticated by ``access``."""
    if payload.get("jsonrpc") != "2.0" or not isinstance(payload.get("method"), str):
        return _jsonrpc_error(payload.get("id"), -32600, "Invalid JSON-RPC 2.0 request")

    req_id = payload.get("id")
    method = payload["method"]
    raw_params = payload.get("params")
    params = {} if raw_params is None else raw_params
    if not isinstance(params, dict):
        return _jsonrpc_error(req_id, -32602, "params must be an object")

    rate = rate_limit if rate_limit is not None else agent_keys.check_rate_limit(access.key.id)
    if not rate.allowed:
        return _jsonrpc_error(
            req_id,
            -32029,
            "For mange forespørsler det siste minuttet. Vent litt og prøv igjen.",
        )

    if method.startswith("notifications/") or "id" not in payload:
        return None

    if method == "ping":
        return _jsonrpc_ok(req_id, {})

    if method == "initialize":
        requested_version = params.get("protocolVersion")
        negotiated_version = (
            requested_version
            if isinstance(requested_version, str)
            and requested_version in SUPPORTED_MCP_PROTOCOL_VERSIONS
            else MCP_PROTOCOL_VERSION
        )
        has_books = False
        try:
            _, membership = await ledger_service.get_company_for_user(
                db, company_id=access.key.company_id, user_id=access.user.id
            )
            has_books = has_permission(membership.role, Permission.LEDGER_READ)
        except CompanyNotFoundError:
            has_books = False
        brand = ext.brand()
        brand_slug = brand.name.strip().lower().replace(" ", "-") or "myntos"
        direct_scopes = ", ".join(sorted(s.value for s in access.key.scope_set)) or "read"
        approval_scopes = ", ".join(sorted(s.value for s in access.key.approval_scope_set))
        approval_note = (
            f" (krever godkjenning på /godkjenning/: {approval_scopes})" if approval_scopes else ""
        )
        scope_summary = f"Tilganger: {direct_scopes}{approval_note}."
        instructions = (
            (
                f"Tilkoblet {brand.name}-selskap #{access.key.company_id} "
                f"({access.company_name}). {scope_summary} "
                "Alle verktøy er strengt låst til dette selskapet. MCP-serveren lar deg lese "
                "regnskap, ubetalte salgsfakturaer, leverandørfakturaer, MVA og prosjektrapporter, "
                "klargjøre fakturautkast og laste opp kvitteringer/PDF-er til Mottatt "
                "(upload_to_mottak), men bokfører aldri bilag og sender aldri fakturaer eller "
                "meldinger på egen hånd. Kall get_agent_permissions for nøyaktig oversikt over "
                "tilganger og sperrer."
            )
            if has_books
            else (
                f"Tilkoblet {brand.name} Timelister & Ansattportal for {access.company_name} "
                f"(selskap #{access.key.company_id}). Kun tilgang til egne timer, tildelte "
                "prosjekter og egne ansattdata, uten innsyn i regnskap eller kolleger."
            )
        )
        return _jsonrpc_ok(
            req_id,
            {
                "protocolVersion": negotiated_version,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                },
                "serverInfo": {
                    "name": f"{brand_slug}-mcp",
                    "title": f"{brand.name} MCP",
                    "version": "1.1.0",
                },
                "instructions": instructions,
            },
        )

    if method == "resources/list":
        try:
            _, membership = await ledger_service.get_company_for_user(
                db, company_id=access.key.company_id, user_id=access.user.id
            )
        except CompanyNotFoundError:
            return _jsonrpc_ok(req_id, {"resources": []})
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return _jsonrpc_ok(req_id, {"resources": []})
        return _jsonrpc_ok(req_id, {"resources": list_widget_resources()})

    if method == "resources/read":
        uri = params.get("uri")
        if not isinstance(uri, str) or not uri.strip():
            return _jsonrpc_error(req_id, -32602, "resources/read requires string uri")
        try:
            _, membership = await ledger_service.get_company_for_user(
                db, company_id=access.key.company_id, user_id=access.user.id
            )
        except CompanyNotFoundError:
            return _jsonrpc_error(req_id, -32002, "Resource not found")
        if not has_permission(membership.role, Permission.LEDGER_READ):
            return _jsonrpc_error(req_id, -32002, "Resource not found")
        html_doc = render_widget_html(uri.strip())
        if html_doc is None:
            return _jsonrpc_error(req_id, -32002, f"Unknown resource URI: {uri}")
        return _jsonrpc_ok(
            req_id,
            {
                "contents": [
                    {
                        "uri": uri.strip(),
                        "mimeType": MCP_APP_MIME_TYPE,
                        "text": html_doc,
                        "_meta": {
                            "ui": {"prefersBorder": True},
                            "openai/widgetPrefersBorder": True,
                        },
                    }
                ]
            },
        )

    if method == "tools/list":
        try:
            _, membership = await ledger_service.get_company_for_user(
                db, company_id=access.key.company_id, user_id=access.user.id
            )
        except CompanyNotFoundError:
            return _jsonrpc_ok(req_id, {"tools": []})
        return _jsonrpc_ok(req_id, {"tools": _tools_for_role(membership.role)})

    if method == "tools/call":
        tool_name = params.get("name")
        raw_arguments = params.get("arguments")
        arguments = {} if raw_arguments is None else raw_arguments
        if not isinstance(tool_name, str) or not isinstance(arguments, dict):
            return _jsonrpc_error(
                req_id, -32602, "tools/call requires string name and object arguments"
            )
        try:
            result = await _call_mcp_tool(
                db,
                access=access,
                tool_name=tool_name,
                arguments=arguments,
                storage=storage,
                request=request,
                background=background,
            )
        except (
            ValueError,
            TypeError,
            OverflowError,
            InvalidOperation,
            LedgerError,
            FakturaError,
            LeverandorError,
            MottakError,
            MvaError,
            IdentityError,
            TimerError,
            OAuthMcpError,
            StorageError,
        ) as exc:
            from myntos.api.errors import error_code, status_for

            # Roll back any partial flushes made before the domain error so the
            # JSON-RPC 200 error response never commits half-written state.
            await db.rollback()
            _mcp_logger = logging.getLogger("myntos.auth.oauth_mcp")
            domain_exc_types = (
                LedgerError,
                FakturaError,
                LeverandorError,
                MottakError,
                MvaError,
                IdentityError,
                TimerError,
            )
            if isinstance(exc, StorageError) or (
                isinstance(exc, domain_exc_types) and status_for(exc) >= 500
            ):
                _mcp_logger.error(
                    "MCP tool %s failed with 5xx domain/storage error (%s)",
                    tool_name,
                    type(exc).__name__,
                    exc_info=exc,
                )
            elif isinstance(exc, TypeError):
                _mcp_logger.error(
                    "MCP tool %s raised unexpected TypeError",
                    tool_name,
                    exc_info=exc,
                )
            else:
                _mcp_logger.warning(
                    "MCP tool %s refused request (%s)",
                    tool_name,
                    type(exc).__name__,
                )
            if isinstance(exc, StorageError):
                result = _mcp_tool_err(
                    "kunne ikke lagre filen akkurat nå. Prøv igjen om litt.",
                    "storage_unavailable",
                )
            elif isinstance(exc, (TypeError, OverflowError)):
                result = _mcp_tool_err(
                    "ugyldige parametere i forespørselen",
                    "invalid_arguments",
                )
            else:
                err_code = (
                    error_code(type(exc))
                    if isinstance(exc, domain_exc_types)
                    else "invalid_arguments"
                )
                result = _mcp_tool_err(str(exc), err_code)
        return _jsonrpc_ok(req_id, result)

    return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")

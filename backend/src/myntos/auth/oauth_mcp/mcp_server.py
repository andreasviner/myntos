"""Streamable HTTP Remote MCP JSON-RPC 2.0 dispatcher."""

from __future__ import annotations

import logging
from decimal import InvalidOperation
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth import agent_keys
from myntos.auth.agent_keys import KeyAccess
from myntos.domain.faktura.errors import FakturaError
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.errors import IdentityError
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import CompanyNotFoundError, LedgerError
from myntos.domain.timer.errors import TimerError

from .errors import OAuthMcpError
from .mcp_accounting import _call_accounting_mcp_tool, _mcp_tool_err
from .mcp_employee import _call_employee_mcp_tool
from .mcp_tools import MCP_PROTOCOL_VERSION, SUPPORTED_MCP_PROTOCOL_VERSIONS, _tools_for_role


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
) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 Remote MCP request authenticated by ``access``."""
    if payload.get("jsonrpc") != "2.0" or not isinstance(payload.get("method"), str):
        return _jsonrpc_error(payload.get("id"), -32600, "Invalid JSON-RPC 2.0 request")

    req_id = payload.get("id")
    method = payload["method"]
    params = payload.get("params") or {}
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
        instructions = (
            (
                f"Tilkoblet Myntos-selskap #{access.key.company_id} ({access.company_name}). "
                "Alle verktøy er strengt låst til dette selskapet. Bokførte bilag er "
                "uforanderlige etter bokføringsloven og kan bare rettes med reversering."
            )
            if has_books
            else (
                f"Tilkoblet Myntos Timelister & Ansattportal for {access.company_name} "
                f"(selskap #{access.key.company_id}). Kun tilgang til egne timer, tildelte "
                "prosjekter og egne ansattdata, uten innsyn i regnskap eller kolleger."
            )
        )
        return _jsonrpc_ok(
            req_id,
            {
                "protocolVersion": negotiated_version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "myntos-mcp", "version": "1.0.0"},
                "instructions": instructions,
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
        arguments = params.get("arguments") or {}
        if not isinstance(tool_name, str) or not isinstance(arguments, dict):
            return _jsonrpc_error(
                req_id, -32602, "tools/call requires string name and object arguments"
            )
        try:
            result = await _call_mcp_tool(
                db, access=access, tool_name=tool_name, arguments=arguments
            )
        except (
            ValueError,
            TypeError,
            InvalidOperation,
            LedgerError,
            FakturaError,
            IdentityError,
            TimerError,
            OAuthMcpError,
        ) as exc:
            from myntos.api.errors import status_for

            # Roll back any partial flushes made before the domain error so the
            # JSON-RPC 200 error response never commits half-written state.
            await db.rollback()
            _mcp_logger = logging.getLogger("myntos.auth.oauth_mcp")
            if (
                isinstance(exc, (LedgerError, FakturaError, IdentityError, TimerError))
                and status_for(exc) >= 500
            ):
                _mcp_logger.error(
                    "MCP tool %s failed with 5xx domain error (%s)",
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
            result = _mcp_tool_err(str(exc), "invalid_arguments")
        return _jsonrpc_ok(req_id, result)

    return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")

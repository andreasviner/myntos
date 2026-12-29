"""Pure ASGI error-logging middlewares for unhandled HTTP exceptions."""

from __future__ import annotations

import logging
import re

from fastapi import status
from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from myntos.core.i18n import current_language
from myntos.core.security import redact_access_log_value
from myntos.domain.server_errors.recorder import ROUTE_ATTRIBUTE, bind_request_scope

_logger = logging.getLogger("myntos.api.errors")
_ERROR_LOGGED_SCOPE_KEY = "_myntos_error_logged"


_MULTI_SLASH_RE = re.compile(r"/+")


def _safe_log_path(path: str, route: str | None) -> str:
    """Redact raw bearer URL tokens and anonymous feedback references in journal logs."""
    if route:
        _, _, route_path = route.partition(" ")
        if route_path:
            return route_path
        return route
    normalized = _MULTI_SLASH_RE.sub("/", path)
    if normalized.startswith("/api/v1/tilbakemeldinger"):
        return "/api/v1/tilbakemeldinger/<redacted>"
    return redact_access_log_value(normalized)


def _route_template_from_scope(scope: Scope) -> str | None:
    """``"GET /api/v1/companies/{company_id}/..."`` from an ASGI scope, never carrying ids."""
    route = getattr(scope.get("route"), "path", None)
    method = scope.get("method")
    if isinstance(route, str) and route and isinstance(method, str) and method:
        return f"{method} {route}"
    return None


class UnhandledErrorMiddleware:
    """Pure ASGI middleware that turns unhandled exceptions into logged 500s inside CORS.

    Using pure ASGI rather than Starlette's ``BaseHTTPMiddleware`` is load-bearing:
    ``BaseHTTPMiddleware`` returns from ``call_next()`` as soon as
    ``http.response.start`` is sent, so exceptions raised afterwards (``DbSession``
    commit failures during yield-dependency teardown, FastAPI ``BackgroundTasks``
    crashes, and mid-stream ``StreamingResponse`` errors) used to escape the
    ``try/except`` completely and go only to ``uvicorn.error``, missing ``/drift/``.

    Keeping this innermost (inside ``CORSMiddleware``) also ensures pre-header 500
    responses still receive ``Access-Control-Allow-Origin`` so browsers see the 500
    instead of a misleading CORS failure.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def tracked_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        with bind_request_scope(scope):
            try:
                await self.app(scope, receive, tracked_send)
            except ClientDisconnect:
                # Normal browser tab close / aborted fetch: not a server failure.
                return
            except Exception:
                route = _route_template_from_scope(scope)
                method = scope.get("method", "?")
                path = scope.get("path", "")
                scope[_ERROR_LOGGED_SCOPE_KEY] = True
                _logger.exception(
                    "unhandled error on %s %s",
                    method,
                    _safe_log_path(path, route),
                    extra={ROUTE_ATTRIBUTE: route},
                )
                if response_started:
                    # Headers are already on the wire; re-raise so the ASGI server
                    # terminates the broken stream cleanly rather than pretending 200 OK.
                    raise
                state = scope.get("state")
                request_id = state.get("request_id") if isinstance(state, dict) else None
                body: dict[str, object] = {
                    "detail": (
                        "Something went wrong on our end."
                        if current_language() == "en"
                        else "Noe gikk galt hos oss."
                    ),
                    "code": "internal_error",
                }
                if isinstance(request_id, str):
                    body["request_id"] = request_id
                response = JSONResponse(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    content=body,
                )
                await response(scope, receive, send)


class OuterErrorLoggingMiddleware:
    """Outermost pure ASGI safety net that logs failures escaping outer middlewares.

    ``SecurityHeadersMiddleware``, ``CORSMiddleware``, ``BodySizeLimitMiddleware``,
    ``IdempotencyMiddleware``, and ``RequestLanguageMiddleware`` sit outside
    :class:`UnhandledErrorMiddleware`. Any exception they raise would otherwise
    reach Starlette's ``ServerErrorMiddleware`` and log only to ``uvicorn.error``,
    bypassing ``myntos.*`` and ``/drift/``. Exceptions already logged by
    :class:`UnhandledErrorMiddleware` are skipped to avoid duplicate rows.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        try:
            await self.app(scope, receive, send)
        except ClientDisconnect:
            return
        except Exception:
            if not scope.get(_ERROR_LOGGED_SCOPE_KEY):
                route = _route_template_from_scope(scope)
                method = scope.get("method", "?")
                path = scope.get("path", "")
                scope[_ERROR_LOGGED_SCOPE_KEY] = True
                _logger.exception(
                    "unhandled middleware error on %s %s",
                    method,
                    _safe_log_path(path, route),
                    extra={ROUTE_ATTRIBUTE: route},
                )
            raise

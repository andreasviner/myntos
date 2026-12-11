"""HTTP security hardening.

Baseline security headers applied to every API response. The API serves
financial data, so responses are additionally marked non-cacheable.

And a ceiling on request bodies, applied before anything reads one.
"""

import json
import re
import uuid
from collections.abc import Awaitable, Callable

from fastapi import Request, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from myntos.core.config import Settings, get_settings

#: Client-supplied ``X-Request-Id`` tokens accepted for correlation echo.
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")

#: Room on top of a per-path upload limit for the multipart framing: the
#: boundaries and each part's headers, and the form's few small fields.
_MULTIPART_ROOM = 1024 * 1024

_SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cache-Control": "no-store",
    # The API is only ever reached over TLS through Caddy; this keeps a
    # browser from being talked into plain HTTP for it on a hostile network.
    "Strict-Transport-Security": "max-age=31536000",
}


def _resolve_request_id(request: Request) -> str:
    incoming = (request.headers.get("X-Request-Id") or "").strip()
    if incoming and _REQUEST_ID_PATTERN.match(incoming):
        return incoming
    return f"req_{uuid.uuid4().hex[:16]}"


async def security_headers_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    request_id = _resolve_request_id(request)
    request.state.request_id = request_id
    response = await call_next(request)
    for header, value in _SECURITY_HEADERS.items():
        response.headers.setdefault(header, value)
    response.headers.setdefault("X-Request-Id", request_id)
    rate_limit = getattr(request.state, "rate_limit", None)
    if rate_limit is not None:
        response.headers["X-RateLimit-Limit"] = str(rate_limit.limit)
        response.headers["X-RateLimit-Remaining"] = str(rate_limit.remaining)
        response.headers["X-RateLimit-Reset"] = str(rate_limit.reset_seconds)
    return response


class BodySizeLimitMiddleware:
    """Refuse a body bigger than any route takes, before anything reads it.

    FastAPI reads and parses the whole body before it resolves a single
    dependency, so before it knows who is asking. Without a ceiling, a 50 MB
    JSON array posted by nobody to any route grew the process by 1.3 GB before
    it was answered 401, and an upload was spooled for as long as its sender
    kept sending. One process serves every company, so that was everyone's
    outage, and Løynd's on the same box.

    The limits, each the largest thing its routes take: ``large_uploads``, a
    multipart limit per path for the routes that read the previous program's
    files (first match wins, and each gets :data:`_MULTIPART_ROOM` on top for
    the parts' own headers, so a file of exactly the limit is let through),
    ``upload`` for any other multipart body (a few bilag, or a key's held
    request), and ``body`` for the rest, which is JSON whose biggest is an
    opening balance.

    A path whose limit is in the gigabytes must not let FastAPI read its body
    for it: FastAPI would spool all of it before the route asked who sent it.
    The SAF-T import (2 GB, for Fiken's complete export) reads its own body,
    after the membership check; the person refused there sent nothing that was
    kept. Its 413 says «2 GB» rather than the 201 MB a person was shown on
    2026-10-27 and took for the limit, room included.

    A declared Content-Length is refused outright: the server never hands the
    app more than that. A body without one is counted as it arrives and cut off
    at the limit; the app then sees the client leave, and whatever it answers
    is dropped behind the 413 already sent.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        body: int,
        upload: int,
        large_uploads: tuple[tuple[re.Pattern[str], int], ...],
        large_bodies: tuple[tuple[re.Pattern[str], int], ...] = (),
        upload_paths: tuple[re.Pattern[str], ...] = (),
        small_bodies: tuple[tuple[re.Pattern[str], int], ...] = (),
    ) -> None:
        self.app = app
        self.body = body
        self.upload = upload
        self.large_uploads = large_uploads
        self.large_bodies = large_bodies
        self.upload_paths = upload_paths
        self.small_bodies = small_bodies

    def _limit(self, scope: Scope) -> tuple[int, int]:
        """The most this request may send, and the limit to name in a refusal."""
        path = scope["path"]
        for paths, limit in self.small_bodies:
            if paths.match(path):
                return limit, limit
        content_type = (_header(scope, b"content-type") or "").strip().lower()
        if not content_type.startswith("multipart/"):
            for paths, limit in self.large_bodies:
                if paths.match(path):
                    return limit, limit
            return self.body, self.body
        for paths, limit in self.large_uploads:
            if paths.match(path):
                return limit + _MULTIPART_ROOM, limit
        if not self.upload_paths or any(paths.match(path) for paths in self.upload_paths):
            return self.upload, self.upload
        return self.body, self.body

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit, named = self._limit(scope)
        declared_values = _headers(scope, b"content-length")
        if declared_values:
            # Reject duplicate or conflicting Content-Length headers and invalid values.
            cleaned = [v.strip() for v in declared_values]
            if len(set(cleaned)) != 1 or not cleaned[0].isdigit() or int(cleaned[0]) > limit:
                await _too_large(send, named)
                return

        received = 0
        refused = False
        started = False

        async def counted() -> Message:
            nonlocal received, refused
            if refused:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    refused = True
                    if not started:
                        await _too_large(send, named)
                    return {"type": "http.disconnect"}
            return message

        async def guarded(message: Message) -> None:
            nonlocal started
            if refused:
                return
            started = True
            await send(message)

        await self.app(scope, counted, guarded)


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope["headers"]:
        if key == name:
            return str(value.decode("latin-1"))
    return None


def _headers(scope: Scope, name: bytes) -> list[str]:
    return [str(value.decode("latin-1")) for key, value in scope["headers"] if key == name]


def _named(limit: int) -> str:
    gigabytes, rest = divmod(limit, 1024**3)
    if gigabytes and not rest:
        return f"{gigabytes} GB"
    megabytes, mb_rest = divmod(limit, 1024**2)
    if megabytes and not mb_rest:
        return f"{megabytes} MB"
    kilobytes = max(1, limit // 1024)
    return f"{kilobytes} KB"


async def _too_large(send: Send, limit: int) -> None:
    body = json.dumps(
        {"detail": f"forespørselen er større enn {_named(limit)}", "code": "request_too_large"},
        ensure_ascii=False,
    ).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"connection", b"close"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


# --- Scoped portal origin isolation (SEC-31) -------------------------------------

# Routes that separated portals (ansatt.myntos.no and timelister.myntos.no) are
# allowed to call with credentialed CORS / CSRF Origin headers. Accounting,
# banking, tax, payroll-run, and operator routes stay reachable ONLY from the
# primary accounting origin (myntos.no).
_PORTAL_COMMON_PATH_RE = re.compile(
    r"^/api/v1/(?:"
    r"health"
    r"|auth(?:/|$)"
    r"|account(?:/|$)"
    r"|companies$"
    r"|companies/logos$"
    r"|klientfeil$"
    r"|tilbakemeldinger(?:/|$)"
    r"|companies/\d+/(?:agent-keys(?:/|$)|ansatt/ki(?:/|$))"
    r")"
)
_ANSATT_PORTAL_PATH_RE = re.compile(r"^/api/v1/companies/\d+/(?:ansatt(?:/|$)|min-lonn(?:/|$))")
_TIMELISTER_PORTAL_PATH_RE = re.compile(
    r"^/api/v1/companies/\d+/(?:"
    r"timelister(?:/|$)"
    r"|timer(?:/|$)"
    r"|members$"
    r"|invitations(?:/|$)"
    r"|lonn/ansatte$"
    r")"
)


def origin_allowed_for_path(
    origin: str | None, path: str, settings: Settings | None = None
) -> bool:
    """Whether ``origin`` is trusted for ``path`` (SEC-31).

    Primary frontend origins in ``cors_origins`` may call any API path.
    Separated employee/timesheets portal origins (``ansatt_base_url`` and
    ``timelister_base_url``, when distinct from ``frontend_base_url``) are
    confined to their portal, auth, account, and feedback endpoints so a
    compromise on a portal subdomain cannot drive accounting or payment APIs.
    """
    if not origin:
        return False
    cfg = settings or get_settings()
    normalized = origin.strip().rstrip("/")
    allowed = {o.strip().rstrip("/") for o in cfg.all_cors_origins if o != "*"}
    if normalized not in allowed:
        return False

    frontend_origin = cfg.frontend_base_url.strip().rstrip("/")
    ansatt_origin = cfg.ansatt_base_url.strip().rstrip("/") if cfg.ansatt_base_url else None
    timelister_origin = (
        cfg.timelister_base_url.strip().rstrip("/") if cfg.timelister_base_url else None
    )

    is_ansatt_only = bool(
        ansatt_origin and normalized == ansatt_origin and ansatt_origin != frontend_origin
    )
    is_timelister_only = bool(
        timelister_origin
        and normalized == timelister_origin
        and timelister_origin != frontend_origin
    )
    if not is_ansatt_only and not is_timelister_only:
        return True
    if _PORTAL_COMMON_PATH_RE.match(path):
        return True
    if is_ansatt_only and _ANSATT_PORTAL_PATH_RE.match(path):
        return True
    return bool(is_timelister_only and _TIMELISTER_PORTAL_PATH_RE.match(path))


class PortalScopedCorsMiddleware:
    """Strip credentialed CORS grants when a portal origin targets a non-portal path (SEC-31)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        origin = _header(scope, b"origin")
        if origin is None or origin_allowed_for_path(origin, scope["path"]):
            await self.app(scope, receive, send)
            return

        # Disallowed origin-for-path: refuse preflights directly and strip any
        # Access-Control-* headers emitted by inner CORSMiddleware on actual responses.
        if scope.get("method") == "OPTIONS" and _header(scope, b"access-control-request-method"):
            body = b"Disallowed CORS origin for path"
            await send(
                {
                    "type": "http.response.start",
                    "status": 403,
                    "headers": [
                        (b"content-type", b"text/plain; charset=utf-8"),
                        (b"content-length", str(len(body)).encode()),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        async def stripped_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [
                    (k, v)
                    for k, v in message.get("headers", [])
                    if not k.lower().startswith(b"access-control-")
                ]
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, stripped_send)

"""HTTP security hardening.

Baseline security headers applied to every API response. The API serves
financial data, so responses are additionally marked non-cacheable.

And a ceiling on request bodies, applied before anything reads one.
"""

import ipaddress
import json
import logging
import re
import uuid
from collections.abc import Sequence
from urllib.parse import urlsplit

from fastapi import Request
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from myntos.core.config import Settings, get_settings

#: Client-supplied ``X-Request-Id`` tokens accepted for correlation echo.
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")

#: Room on top of a per-path upload limit for the multipart framing: the
#: boundaries and each part's headers, and the form's few small fields.
_MULTIPART_ROOM = 1024 * 1024

# 20 decimal digits exceeds signed 64-bit max (~9.2e18) and stops Python 3.11+
# ``int()`` from raising ``ValueError`` past ``int_max_str_digits`` (4,300) on
# oversized or zero-padded Content-Length headers.
_MAX_CONTENT_LENGTH_DIGITS = 20


def _exceeds_declared_content_length(declared_values: Sequence[str], max_bytes: int) -> bool:
    """Return True when ``Content-Length`` headers are invalid, conflicting, or > ``max_bytes``."""
    if not declared_values:
        return False
    cleaned = [v.strip() for v in declared_values]
    value = cleaned[0]
    return (
        len(set(cleaned)) != 1
        or not value
        or len(value) > _MAX_CONTENT_LENGTH_DIGITS
        or not value.isascii()
        or not value.isdigit()
        or int(value) > max_bytes
    )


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


def _resolve_request_id(headers: Headers) -> str:
    incoming = (headers.get("X-Request-Id") or "").strip()
    if incoming and _REQUEST_ID_PATTERN.match(incoming):
        return incoming
    return f"req_{uuid.uuid4().hex[:16]}"


class SecurityHeadersMiddleware:
    """Pure ASGI middleware adding security, correlation, and rate-limit headers.

    Pure ASGI avoids ``BaseHTTPMiddleware``'s per-request task group and ensures
    clean ``ClientDisconnect`` returns from inner middleware never raise
    ``RuntimeError("No response returned.")``.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        state = scope.setdefault("state", {})
        request_id = _resolve_request_id(Headers(scope=scope))
        state["request_id"] = request_id

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for header, value in _SECURITY_HEADERS.items():
                    headers.setdefault(header, value)
                headers.setdefault("X-Request-Id", request_id)
                rate_limit = state.get("rate_limit")
                if rate_limit is not None:
                    headers["X-RateLimit-Limit"] = str(rate_limit.limit)
                    headers["X-RateLimit-Remaining"] = str(rate_limit.remaining)
                    headers["X-RateLimit-Reset"] = str(rate_limit.reset_seconds)
            await send(message)

        await self.app(scope, receive, send_with_headers)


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
        raw_path = scope["path"]
        path = re.sub(r"/+", "/", raw_path)
        trimmed_path = path.rstrip("/") or "/"
        for paths, limit in self.small_bodies:
            if paths.match(path) or paths.match(trimmed_path):
                return limit, limit
        # Never grant elevated body/upload limits to paths with dot-segments or backslashes.
        if "\\" in raw_path or any(seg in (".", "..") for seg in path.split("/")):
            return self.body, self.body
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
        if _exceeds_declared_content_length(declared_values, limit):
            await _too_large(send, named, scope=scope)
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
                        await _too_large(send, named, scope=scope)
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
        if key.lower() == name:
            return str(value.decode("latin-1"))
    return None


def _headers(scope: Scope, name: bytes) -> list[str]:
    return [str(value.decode("latin-1")) for key, value in scope["headers"] if key.lower() == name]


def _named(limit: int) -> str:
    gigabytes, rest = divmod(limit, 1024**3)
    if gigabytes and not rest:
        return f"{gigabytes} GB"
    megabytes, mb_rest = divmod(limit, 1024**2)
    if megabytes and not mb_rest:
        return f"{megabytes} MB"
    kilobytes = max(1, limit // 1024)
    return f"{kilobytes} KB"


def _scope_is_english(scope: Scope | None) -> bool:
    """Resolve request language from raw ASGI headers (runs outside RequestLanguageMiddleware)."""
    if scope is None:
        return False
    from myntos.core.i18n import is_english, parse_accept_language, parse_language_tag

    explicit = parse_language_tag(_header(scope, b"x-myntos-language"))
    if explicit is not None:
        return is_english(explicit)
    from_accept = parse_accept_language(_header(scope, b"accept-language"))
    if from_accept is not None:
        return is_english(from_accept)
    return False


async def _too_large(send: Send, limit: int, *, scope: Scope | None = None) -> None:
    size_label = _named(limit)
    detail = (
        f"The request exceeds {size_label}."
        if _scope_is_english(scope)
        else f"forespørselen er større enn {size_label}"
    )
    body = json.dumps(
        {"detail": detail, "code": "request_too_large"},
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
# banking, tax, payroll-run, account-security, PSD2-grant, and operator routes
# stay reachable ONLY from the primary accounting origin (myntos.no).
#
# Credential/identity-binding auth routes (password change, email-change
# confirmation, BankID email switch/release, and OIDC/BankID linking) remain
# primary-origin only even under ``/api/v1/auth/``.
_PORTAL_AUTH_BLOCKED_RE = re.compile(
    r"^/api/v1/auth/(?:"
    r"password"
    r"|email-change/confirm"
    r"|switch-to-email/confirm"
    r"|email/release"
    r"|bankid/link"
    r"|[^/]+/link"
    r")$"
)
_PORTAL_COMMON_PATH_RE = re.compile(
    r"^/api/v1/(?:"
    r"health$"
    r"|auth(?:/|$)"
    r"|account/preferences$"
    r"|klientfeil$"
    r"|tilbakemeldinger(?:/|$)"
    r"|companies/\d+/(?:agent-keys(?:/\d+)?$|ansatt/ki(?:/|$))"
    r")"
)
# Read-only endpoints exposed to separated portals: GET/HEAD only so a portal
# compromise cannot create companies (POST /companies).
_PORTAL_COMMON_READ_ONLY_RE = re.compile(r"^/api/v1/(?:companies$|companies/logos$)")
_ANSATT_PORTAL_PATH_RE = re.compile(r"^/api/v1/companies/\d+/(?:ansatt(?:/|$)|min-lonn(?:/|$))")
# Timelister portal write/read routes, narrowed to the exact subpaths used by
# timelister/src/lib/api.ts (blocking project creation/editing, invoicing,
# profitability, and employee creation).
_TIMELISTER_PORTAL_PATH_RE = re.compile(
    r"^/api/v1/companies/\d+/(?:"
    r"timelister(?:/|$)"
    r"|timer/timelister/(?:team$|perioder(?:/(?:\d+/(?:godkjenn|avvis|overfor-lonn)|godkjenn-flere))?$)"
    r"|timer/prosjekter/\d+/medlemmer$"
    r"|timer/aktiviteter(?:/\d+)?$"
    r"|invitations(?:/|$)"
    r")"
)
_TIMELISTER_PORTAL_READ_ONLY_RE = re.compile(
    r"^/api/v1/companies/\d+/(?:timer/prosjekter$|members$|lonn/ansatte$)"
)
_SAFE_READ_METHODS = frozenset({"GET", "HEAD"})


def _portal_origin_flags(origin: str | None, settings: Settings | None = None) -> tuple[bool, bool]:
    """Return ``(is_ansatt_only, is_timelister_only)`` for an ``Origin`` header value."""
    if not origin:
        return False, False
    cfg = settings or get_settings()
    normalized = origin.strip().rstrip("/").lower()
    frontend_origin = cfg.frontend_base_url.strip().rstrip("/").lower()
    ansatt_origin = cfg.ansatt_base_url.strip().rstrip("/").lower() if cfg.ansatt_base_url else None
    timelister_origin = (
        cfg.timelister_base_url.strip().rstrip("/").lower() if cfg.timelister_base_url else None
    )
    is_ansatt_only = bool(
        ansatt_origin and normalized == ansatt_origin and ansatt_origin != frontend_origin
    )
    is_timelister_only = bool(
        timelister_origin
        and normalized == timelister_origin
        and timelister_origin != frontend_origin
    )
    return is_ansatt_only, is_timelister_only


def is_portal_origin(request: Request, settings: Settings | None = None) -> bool:
    """Whether ``request`` came from a separated portal origin (``ansatt`` or ``timelister``)."""
    is_ansatt_only, is_timelister_only = _portal_origin_flags(
        request.headers.get("Origin"), settings
    )
    return is_ansatt_only or is_timelister_only


def origin_allowed_for_path(
    origin: str | None,
    path: str,
    settings: Settings | None = None,
    *,
    method: str | None = None,
) -> bool:
    """Whether ``origin`` is trusted for ``path`` (and HTTP ``method``) (SEC-31).

    Primary frontend origins in ``cors_origins`` may call any API path.
    Separated employee/timesheets portal origins (``ansatt_base_url`` and
    ``timelister_base_url``, when distinct from ``frontend_base_url``) are
    confined to their portal, auth (excluding password change and identity
    linking), preferences, and feedback endpoints, with read-only endpoints
    restricted to ``GET``/``HEAD`` so a compromise on a portal subdomain cannot
    drive accounting, company creation, payroll creation, or payment APIs.
    """
    if not origin:
        return False
    cfg = settings or get_settings()
    normalized = origin.strip().rstrip("/").lower()
    allowed = {o.strip().rstrip("/").lower() for o in cfg.all_cors_origins if o != "*"}
    if normalized not in allowed:
        return False

    is_ansatt_only, is_timelister_only = _portal_origin_flags(origin, cfg)
    if not is_ansatt_only and not is_timelister_only:
        return True
    if "\\" in path:
        return False
    normalized_path = re.sub(r"/+", "/", path).rstrip("/")
    if any(seg in (".", "..") for seg in normalized_path.split("/")):
        return False
    if _PORTAL_AUTH_BLOCKED_RE.match(normalized_path):
        return False
    is_read_method = method is None or method.strip().upper() in _SAFE_READ_METHODS
    if _PORTAL_COMMON_PATH_RE.match(normalized_path):
        return True
    if is_read_method and _PORTAL_COMMON_READ_ONLY_RE.match(normalized_path):
        return True
    if is_ansatt_only and _ANSATT_PORTAL_PATH_RE.match(normalized_path):
        return True
    if is_timelister_only:
        if _TIMELISTER_PORTAL_PATH_RE.match(normalized_path):
            return True
        if is_read_method and _TIMELISTER_PORTAL_READ_ONLY_RE.match(normalized_path):
            return True
    return False


# --- Production CORS origin sanitization -----------------------------------------

_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})  # noqa: S104


def is_insecure_production_origin(origin: str) -> bool:
    """Whether ``origin`` uses plain HTTP, loopback/unspecified host, or malformed syntax."""
    # Reject control characters and Unicode line separators BEFORE stripping so
    # ``str.strip()`` and Python's WHATWG-aligned ``urlsplit`` cannot silently
    # drop ``\r``, ``\n``, ``\t``, ``\x85``, or ``\u2028``/``\u2029``.
    if any(
        ord(ch) < 0x20
        or 0x7F <= ord(ch) <= 0x9F
        or 0xD800 <= ord(ch) <= 0xDFFF
        or ch in "\u0085\u2028\u2029"
        for ch in origin
    ):
        return True
    cleaned = origin.strip()
    if not cleaned or cleaned == "*":
        return True
    if "\\" in cleaned or any(ch.isspace() for ch in cleaned):
        return True
    try:
        parsed = urlsplit(cleaned)
        _ = parsed.port
    except ValueError:
        return True
    if parsed.scheme.lower() != "https":
        return True
    if (
        parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        return True
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or host in _LOOPBACK_HOSTS or host.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if ip.is_loopback or ip.is_unspecified:
        return True
    mapped = getattr(ip, "ipv4_mapped", None)
    return bool(mapped is not None and (mapped.is_loopback or mapped.is_unspecified))


def split_production_cors_origins(origins: Sequence[str]) -> tuple[list[str], list[str]]:
    """Split ``origins`` into ``(safe_https_origins, stripped_insecure_origins)``."""
    safe: list[str] = []
    stripped: list[str] = []
    for origin in origins:
        if is_insecure_production_origin(origin):
            stripped.append(origin)
        else:
            safe.append(origin)
    return safe, stripped


def raw_cors_origins(settings: Settings) -> list[str]:
    """Deduplicated configured CORS/CSRF origins including frontend and portal base URLs."""
    origins: list[str] = []
    # Include ``frontend_base_url`` automatically so single-origin self-hosted
    # deployments that set ``FRONTEND_BASE_URL=https://regnskap.example.no``
    # never reject same-origin cookie writes if ``CORS_ORIGINS`` was forgotten.
    # In production, skip an untouched HTTP/loopback default so tests that only
    # configure ``cors_origins`` do not emit a spurious stripped-origin warning.
    frontend = settings.frontend_base_url.strip().rstrip("/")
    include_frontend = (
        bool(frontend)
        and settings.environment == "production"
        and not is_insecure_production_origin(frontend)
    )
    candidates = (
        *settings.cors_origins,
        frontend if include_frontend else None,
        settings.timelister_base_url,
        settings.ansatt_base_url,
    )
    for candidate in candidates:
        if candidate and (cleaned := candidate.strip().rstrip("/")) and cleaned not in origins:
            origins.append(cleaned)
    return origins


def resolve_cors_origins(settings: Settings) -> list[str]:
    """Trusted CORS/CSRF origins for ``settings`` (strips plain HTTP/loopback in production)."""
    origins = raw_cors_origins(settings)
    if settings.environment != "production":
        return origins
    safe, _ = split_production_cors_origins(origins)
    return safe


def enforce_production_settings(settings: Settings) -> None:
    """Validate production guardrails and warn if insecure CORS origins were stripped."""
    if settings.environment != "production":
        return
    origins = raw_cors_origins(settings)
    if "*" in origins:
        raise ValueError("Wildcard CORS ('*') is forbidden in production")
    _, stripped = split_production_cors_origins(origins)
    if stripped:
        logging.getLogger("myntos.core.config").warning(
            "Stripped %d insecure CORS origin(s) in production: %s",
            len(stripped),
            ", ".join(repr(origin) for origin in stripped),
        )
    if settings.webhook_allow_insecure_urls:
        raise ValueError("WEBHOOK_ALLOW_INSECURE_URLS must be false in production")
    if (
        settings.smtp_host
        and settings.smtp_tls_mode == "none"
        and settings.smtp_host.strip().lower() not in {"localhost", "127.0.0.1", "::1"}
    ):
        raise ValueError("SMTP_TLS_MODE=none is forbidden for non-loopback SMTP in production")
    if settings.database_url == "postgresql+asyncpg://myntos:myntos@localhost:5432/myntos":
        raise ValueError("Default development DATABASE_URL credentials are forbidden in production")


# --- Access log redaction for bearer URL tokens & OAuth query params -------------

_VIS_DOKUMENT_TOKEN_RE = re.compile(r"(/vis-dokument/+)([^/?#\s\"']+)")
_CALENDAR_TOKEN_RE = re.compile(r"(/frister/kalender/+)([^/?#\s\"']+)")
_SENSITIVE_QUERY_PARAM_RE = re.compile(
    r"([?&](?:t|code|state|token|access_token|refresh_token|id_token"
    r"|client_secret|code_verifier|api_key|secret)=)([^&\s\"'#]*)",
    re.IGNORECASE,
)


def _redact_calendar_match(match: re.Match[str]) -> str:
    prefix, segment = match.group(1), match.group(2)
    if segment.endswith(".ics"):
        return f"{prefix}[REDACTED].ics"
    return f"{prefix}[REDACTED]"


def redact_access_log_value(value: str) -> str:
    """Scrub long-lived path bearer tokens and sensitive OAuth/token query params."""
    redacted = _VIS_DOKUMENT_TOKEN_RE.sub(r"\g<1>[REDACTED]", value)
    redacted = _CALENDAR_TOKEN_RE.sub(_redact_calendar_match, redacted)
    return _SENSITIVE_QUERY_PARAM_RE.sub(r"\g<1>[REDACTED]", redacted)


class _RedactSensitiveAccessLog(logging.Filter):
    """Redact bearer path tokens and OAuth query params from ``uvicorn.access`` records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_access_log_value(record.msg)
        args = record.args
        if isinstance(args, tuple):
            record.args = tuple(
                redact_access_log_value(arg) if isinstance(arg, str) else arg for arg in args
            )
        elif isinstance(args, dict):
            record.args = {
                key: redact_access_log_value(val) if isinstance(val, str) else val
                for key, val in args.items()
            }
        return True


def redact_sensitive_access_logs() -> None:
    """Install :class:`_RedactSensitiveAccessLog` on ``uvicorn.access`` once."""
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(existing, _RedactSensitiveAccessLog) for existing in access.filters):
        access.addFilter(_RedactSensitiveAccessLog())


# --- Bounded streaming body reader -----------------------------------------------


async def read_bounded_body(request: Request, *, max_bytes: int) -> bytes | None:
    """Read ``request`` body up to ``max_bytes``; return ``None`` if exceeded."""
    if _exceeds_declared_content_length(request.headers.getlist("content-length"), max_bytes):
        return None

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


class PortalScopedCorsMiddleware:
    """Strip credentialed CORS grants when a portal origin targets a non-portal path (SEC-31)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        origin = _header(scope, b"origin")
        is_preflight = scope.get("method") == "OPTIONS" and bool(
            _header(scope, b"access-control-request-method")
        )
        effective_method = (
            _header(scope, b"access-control-request-method")
            if is_preflight
            else scope.get("method")
        )
        if origin is None or origin_allowed_for_path(
            origin, scope["path"], method=effective_method
        ):
            # On CORS preflights from separated portal origins, clamp the
            # inner CORSMiddleware's ``Access-Control-Allow-Methods`` list to
            # methods actually permitted for this path so a read-only preflight
            # (e.g. GET /api/v1/companies) cannot poison the browser preflight
            # cache with POST/PUT/PATCH/DELETE.
            if origin is not None and is_preflight and any(_portal_origin_flags(origin)):
                path = scope["path"]

                async def narrowed_preflight_send(message: Message) -> None:
                    if message["type"] == "http.response.start":
                        new_headers: list[tuple[bytes, bytes]] = []
                        for k, v in message.get("headers", []):
                            if k.lower() == b"access-control-allow-methods":
                                permitted = [
                                    m
                                    for raw_m in v.decode("latin-1").split(",")
                                    if (m := raw_m.strip().upper())
                                    and origin_allowed_for_path(origin, path, method=m)
                                ]
                                if permitted:
                                    new_headers.append((k, ", ".join(permitted).encode("latin-1")))
                            else:
                                new_headers.append((k, v))
                        message = {**message, "headers": new_headers}
                    await send(message)

                await self.app(scope, receive, narrowed_preflight_send)
                return
            await self.app(scope, receive, send)
            return

        # Disallowed origin-for-path: refuse preflights directly and strip any
        # Access-Control-* headers emitted by inner CORSMiddleware on actual responses.
        if is_preflight:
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

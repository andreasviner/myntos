"""Anonymous, zero-PII client runtime error reporting (``POST /api/v1/klientfeil``).

Captures unhandled JS errors, unhandled promise rejections, corrupt SSE frames,
non-JSON 5xx responses, local upload failures, and cross-company response
guards from the three Myntos web frontends (``myntos.no``,
``timelister.myntos.no``, ``ansatt.myntos.no``) and the native mobile app
(``mobile``) so client-side defects reach ``/drift/`` and the hourly operator
notice alongside server errors (docs/operator.md).

Privacy and anti-abuse invariants:
- No authentication, no cookies read, no user or company IDs, no IP stored.
- Access-log lines for this route are suppressed from ``uvicorn.access`` via
  :func:`keep_out_of_the_access_log`, matching ``/api/v1/tilbakemeldinger``.
- Body parsing happens manually with a 16 KiB ceiling so malformed or hostile
  payloads never trigger FastAPI's ``RequestValidationError`` handler (which
  logs at ERROR and would amplify spam onto ``/drift/``).
- Every persisted field is strictly allowlisted: ``template`` comes from a
  server-owned table keyed by ``kind``, ``exception`` must be a short code
  identifier, ``page`` is normalized to a relative path without query/hash/IDs,
  frames accept only Myntos-owned asset/page/mobile paths with ``code=None``.
- Web apps require a trusted ``Origin`` in ``settings.all_cors_origins``; the
  native ``mobile`` app requires no ``Origin`` header and
  ``X-Myntos-Client: mobile_app``. Both share a global in-memory rate limit
  (no IP addresses tracked).
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections import deque
from typing import Any

from fastapi import APIRouter, Request, Response, status

from myntos.core.config import get_settings
from myntos.core.security import read_bounded_body
from myntos.domain.server_errors import recorder

PATH = "/klientfeil"
_FULL_PATH = f"/api/v1{PATH}"

router = APIRouter(tags=["meta"])

#: Hard byte ceiling on incoming client-error JSON payloads.
MAX_BODY_BYTES = 16 * 1024

#: Maximum stack frames retained per browser report.
MAX_FRAMES = 25

#: Global sliding-window rate limit (accepted reports per window, zero IPs kept).
_RATE_WINDOW_SECONDS = 60.0
_MAX_REPORTS_PER_WINDOW = 60

_WEB_APPS = frozenset({"web", "timelister", "ansatt"})
_ALLOWED_APPS = _WEB_APPS | frozenset({"mobile"})

# Server-owned static templates keyed by allowlisted ``kind``. The client never
# supplies arbitrary text that reaches ``server_error.template``.
_TEMPLATES: dict[str, str] = {
    "unhandled_error": "Unhandled error in browser",
    "unhandled_rejection": "Unhandled promise rejection in browser",
    "api_invalid_json": "API returned invalid JSON in browser",
    "api_unexpected_5xx": "API returned non-JSON 5xx in browser",
    "sse_corrupt_frame": "Corrupt SSE frame in browser",
    "wrong_company": "Cross-company API response mismatch in browser",
    "caught_error": "Unexpected runtime error in browser",
    "upload_error": "File upload failed in browser",
    "untranslated_en_ui": "Untranslated or mixed Norwegian text in English UI",
}

_MOBILE_TEMPLATES: dict[str, str] = {
    "unhandled_error": "Unhandled error in mobile app",
    "unhandled_rejection": "Unhandled promise rejection in mobile app",
    "api_invalid_json": "API returned invalid JSON in mobile app",
    "api_unexpected_5xx": "API returned non-JSON 5xx in mobile app",
    "sse_corrupt_frame": "Corrupt SSE frame in mobile app",
    "wrong_company": "Cross-company API response mismatch in mobile app",
    "caught_error": "Unexpected runtime error in mobile app",
    "upload_error": "File upload failed in mobile app",
    "untranslated_en_ui": "Untranslated or mixed Norwegian text in mobile app",
}

# Explicit allowlist of standard JS/DOM and Myntos exception class names (SEC-29).
# Arbitrary client-supplied identifiers collapse to "Error" so an unauthenticated
# caller cannot mint unbounded distinct fingerprints in server_error.
_ALLOWED_EXCEPTIONS = frozenset(
    {
        "Error",
        "TypeError",
        "ReferenceError",
        "RangeError",
        "SyntaxError",
        "URIError",
        "EvalError",
        "AggregateError",
        "DOMException",
        "AbortError",
        "SecurityError",
        "NetworkError",
        "FetchError",
        "NotAllowedError",
        "InvalidStateError",
        "QuotaExceededError",
        "TimeoutError",
        "DataError",
        "DataCloneError",
        "ChunkLoadError",
        "UnhandledRejection",
        "PromiseRejection",
        "ApiError",
        "WrongCompanyError",
        "CompanyMismatchError",
        "I18nLeakError",
    }
)

_PAGE_CHAR_RE = re.compile(r"^/[A-Za-z0-9/_.{}\-]*\Z")
_FILE_RE = re.compile(
    r"^(?:/|(/_astro/|frontend/|timelister/|ansatt/|mobile/|/)[A-Za-z0-9/_.\-()]{1,199})\Z"
)
_FUNC_RE = re.compile(r"^[A-Za-z0-9_$.<>/\-]{1,120}\Z")
_MULTI_SLASH_RE = re.compile(r"/+")
_NUMERIC_SEGMENT_RE = re.compile(r"/\d+(?=/|$)")
_UUID_SEGMENT_RE = re.compile(
    r"/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?=/|$)"
)
_LONG_TOKEN_SEGMENT_RE = re.compile(r"/[A-Za-z0-9_-]{20,}(?=/|$)")

_rate_lock = threading.Lock()
_recent_timestamps: deque[float] = deque()


def reset_rate_limit() -> None:
    """Clear the in-memory report rate limiter. For tests."""
    with _rate_lock:
        _recent_timestamps.clear()


def _allow_rate(now: float | None = None) -> bool:
    ts = time.monotonic() if now is None else now
    cutoff = ts - _RATE_WINDOW_SECONDS
    with _rate_lock:
        while _recent_timestamps and _recent_timestamps[0] < cutoff:
            _recent_timestamps.popleft()
        if len(_recent_timestamps) >= _MAX_REPORTS_PER_WINDOW:
            return False
        _recent_timestamps.append(ts)
        return True


class _NotClientErrorRoute(logging.Filter):
    """Drops uvicorn's access-log line for ``/api/v1/klientfeil`` so no IP is logged."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            normalized = _MULTI_SLASH_RE.sub("/", args[2])
            return not (
                normalized == _FULL_PATH
                or normalized.startswith((f"{_FULL_PATH}/", f"{_FULL_PATH}?"))
            )
        return True


def keep_out_of_the_access_log() -> None:
    """Install :class:`_NotClientErrorRoute` on ``uvicorn.access`` once."""
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(existing, _NotClientErrorRoute) for existing in access.filters):
        access.addFilter(_NotClientErrorRoute())


def _origin_allowed(origin: str | None) -> bool:
    settings = get_settings()
    allowed = [o for o in settings.all_cors_origins if o != "*"]
    if not origin:
        return False
    normalized = origin.strip().rstrip("/").lower()
    return any(candidate.strip().rstrip("/").lower() == normalized for candidate in allowed)


def _is_mobile_client_request(request: Request) -> bool:
    """Whether ``request`` came from the native mobile companion app.

    Native iOS/Android ``fetch`` omits browser ``Origin`` headers and sends
    ``X-Myntos-Client: mobile_app``. Rejecting any request carrying an
    untrusted ``Origin`` stops cross-site web pages from targeting ``mobile``.
    """
    if request.headers.get("origin") is not None:
        return False
    return (request.headers.get("x-myntos-client") or "").strip().lower() == "mobile_app"


def _sanitize_page(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        return None
    cleaned = raw.strip()
    if not cleaned or "://" in cleaned or "@" in cleaned or ".." in cleaned:
        return None
    cleaned = cleaned.split("?", 1)[0].split("#", 1)[0]
    if not cleaned.startswith("/"):
        return None
    cleaned = _MULTI_SLASH_RE.sub("/", cleaned)
    cleaned = _UUID_SEGMENT_RE.sub("/{id}", cleaned)
    cleaned = _NUMERIC_SEGMENT_RE.sub("/{id}", cleaned)
    cleaned = _LONG_TOKEN_SEGMENT_RE.sub("/{id}", cleaned)
    if len(cleaned) > 200 or not _PAGE_CHAR_RE.match(cleaned):
        return None
    return cleaned


def _sanitize_exception(raw: object) -> str:
    if isinstance(raw, str):
        candidate = raw.strip()
        if candidate in _ALLOWED_EXCEPTIONS:
            return candidate
    return "Error"


def _sanitize_frames(raw: object, *, page: str) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    frames: list[dict[str, Any]] = []
    for item in raw[-MAX_FRAMES:]:
        if not isinstance(item, dict):
            continue
        raw_file = item.get("file")
        if not isinstance(raw_file, str):
            continue
        file_path = raw_file.strip().split("?", 1)[0].split("#", 1)[0]
        if (
            not file_path
            or ".." in file_path
            or "://" in file_path
            or "@" in file_path
            or not _FILE_RE.match(file_path)
        ):
            continue
        file_path = _MULTI_SLASH_RE.sub("/", file_path)
        if not (
            file_path.startswith(("/_astro/", "frontend/", "timelister/", "ansatt/", "mobile/"))
            or file_path == page
        ):
            continue
        raw_line = item.get("line")
        if isinstance(raw_line, bool) or not isinstance(raw_line, int):
            line_no = 0
        else:
            line_no = max(0, min(raw_line, 1_000_000))
        raw_func = item.get("function")
        func_name = "<anonymous>"
        if isinstance(raw_func, str):
            candidate = raw_func.strip()
            if candidate and _FUNC_RE.match(candidate) and "@" not in candidate:
                func_name = candidate
        frames.append(
            {
                "file": file_path,
                "line": line_no,
                "function": func_name,
                # Never accept client-supplied source lines.
                "code": None,
            }
        )
    return frames


def _is_unowned_web_unhandled_error(*, kind: str, frames: list[dict[str, Any]], page: str) -> bool:
    """Drop opaque frameless or line-1 document-URL injections even from cached tabs.

    All bundled first-party web code lives under ``/_astro/`` and every
    executable inline ``<script is:inline>`` runs inside a named
    ``myntosInline*`` function starting on line 2+. An ``unhandled_error`` with
    zero first-party frames (e.g. iOS ``WKWebView`` ``WKUserScript`` /
    ``evaluateJavaScript``, extension ``eval`` / ``<anonymous>`` / ``VM*``
    scripts) or a sole ``<page>:1`` ``<anonymous>``/``<global>`` frame comes
    from host/extension injections rather than Myntos code.
    """
    if kind != "unhandled_error":
        return False
    if len(frames) == 0:
        return True
    if len(frames) != 1:
        return False
    frame = frames[0]
    return (
        frame["file"] == page
        and frame["line"] <= 1
        and frame["function"] in ("<anonymous>", "<global>")
    )


@router.post(
    PATH,
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        204: {"description": "Report accepted (or dropped by rate limiter)."},
        400: {"description": "Malformed or rejected client error payload."},
        403: {"description": "Untrusted Origin header."},
    },
)
async def report_client_error(request: Request) -> Response:
    """Record an anonymous, zero-PII browser runtime error from a Myntos frontend.

    Accepts structured crash metadata (app identifier, allowlisted error kind,
    exception type name, normalized relative page path, and first-party script
    stack frames without messages or values) from trusted Myntos browser origins
    and counts it into the operator error log without storing cookies, user or
    company IDs, or client IP addresses. Not callable by API keys.
    """
    origin = request.headers.get("origin")
    trusted_browser = _origin_allowed(origin)
    trusted_mobile = _is_mobile_client_request(request)
    if not trusted_browser and not trusted_mobile:
        return Response(status_code=status.HTTP_403_FORBIDDEN)

    raw_body = await read_bounded_body(request, max_bytes=MAX_BODY_BYTES)
    if not raw_body:
        return Response(status_code=status.HTTP_400_BAD_REQUEST)

    try:
        payload: object = json.loads(raw_body)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return Response(status_code=status.HTTP_400_BAD_REQUEST)

    if not isinstance(payload, dict):
        return Response(status_code=status.HTTP_400_BAD_REQUEST)

    app_name = payload.get("app")
    if not isinstance(app_name, str) or app_name not in _ALLOWED_APPS:
        return Response(status_code=status.HTTP_400_BAD_REQUEST)

    if app_name == "mobile" and not trusted_mobile:
        return Response(status_code=status.HTTP_403_FORBIDDEN)
    if app_name in _WEB_APPS and not trusted_browser:
        return Response(status_code=status.HTTP_403_FORBIDDEN)

    kind = payload.get("kind")
    if not isinstance(kind, str) or kind not in _TEMPLATES:
        return Response(status_code=status.HTTP_400_BAD_REQUEST)

    page = _sanitize_page(payload.get("page"))
    if page is None:
        return Response(status_code=status.HTTP_400_BAD_REQUEST)

    exception_name = _sanitize_exception(payload.get("exception"))
    frames = _sanitize_frames(payload.get("frames"), page=page)

    if app_name in _WEB_APPS and _is_unowned_web_unhandled_error(
        kind=kind, frames=frames, page=page
    ):
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    if not _allow_rate():
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    template = _MOBILE_TEMPLATES[kind] if app_name == "mobile" else _TEMPLATES[kind]
    recorder.record_client_error(
        logger_name=f"myntos.frontend.{app_name}",
        template=template,
        route=page,
        exception=exception_name,
        frames=frames,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)

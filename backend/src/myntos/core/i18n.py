"""Request and user language resolution for Myntos (Norwegian Bokmål and English).

Myntos defaults to Norwegian Bokmål (``"nb"``) everywhere so existing API
clients, tests, and Norwegian bookkeeping workflows see zero behaviour change.
Clients opt into English (``"en"``) either per-request via ``X-Myntos-Language``
or ``Accept-Language``, or persistently via ``app_user.preferred_language``
(updated at ``PATCH /api/v1/account/preferences``).

Resolution precedence for any HTTP request:
1. Explicit ``X-Myntos-Language`` header (``nb`` or ``en``) when valid.
2. Explicit ``Accept-Language`` header parsed per RFC 9110 q-values when it
   names a supported language (``en*`` -> ``"en"``; ``nb*`` / ``no*`` / ``nn*`` -> ``"nb"``).
3. Authenticated user's ``preferred_language`` when resolved in ``api.deps`` and
   no explicit request header overrode it.
4. Default ``"nb"``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from contextvars import ContextVar
from typing import Literal

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

Language = Literal["nb", "en"]

DEFAULT_LANGUAGE: Language = "nb"

# Hard caps on untrusted request language headers so hostile inputs with
# thousands of comma/semicolon delimiters cannot force quadratic work or large
# temporary allocations on every request.
_MAX_LANGUAGE_TAG_LEN = 64
_MAX_ACCEPT_LANGUAGE_LEN = 2048
_MAX_ACCEPT_LANGUAGE_PARTS = 32
_MAX_ACCEPT_LANGUAGE_PARAMS = 8

_BCP47_TAG_RE = re.compile(r"^[a-z]{2,3}(?:-[a-z0-9]{1,8})*$")
# RFC 9110 qvalue (extended up to 6 fractional digits for lenient clients),
# rejecting NaN/Inf/scientific notation/underscores/signs and giant digit runs.
_QVALUE_RE = re.compile(r"^(?:0(?:\.\d{0,6})?|1(?:\.0{0,6})?)$")

_current_lang: ContextVar[Language] = ContextVar("myntos_request_language", default="nb")
_explicit_header: ContextVar[bool] = ContextVar("myntos_language_explicit", default=False)


def normalize_language(value: str | None) -> Language:
    """Coerce a language tag (``"en-GB"``, ``"nb-NO"``, ``"no"``) to a supported code."""
    parsed = parse_language_tag(value)
    return parsed if parsed is not None else DEFAULT_LANGUAGE


def parse_language_tag(value: str | None) -> Language | None:
    """Map one BCP-47 primary tag to ``"nb"`` or ``"en"``, or ``None`` if unsupported."""
    if not value:
        return None
    stripped = value.strip()
    if not stripped or len(stripped) > _MAX_LANGUAGE_TAG_LEN:
        return None
    normalized = stripped.lower().replace("_", "-")
    if not _BCP47_TAG_RE.match(normalized):
        return None
    primary = normalized.split("-", 1)[0]
    if primary == "en":
        return "en"
    if primary in {"nb", "no", "nn"}:
        return "nb"
    return None


def parse_accept_language(header: str | None) -> Language | None:
    """Parse an HTTP ``Accept-Language`` header (RFC 9110) into ``"nb"`` or ``"en"``.

    Returns ``None`` when the header is missing, blank, or only names languages
    Myntos does not serve (including ``*``), so callers can fall back cleanly to
    the signed-in user's preference or ``"nb"``.
    """
    if not header:
        return None
    bounded = header[:_MAX_ACCEPT_LANGUAGE_LEN].strip()
    if not bounded:
        return None

    candidates: list[tuple[float, int, Language]] = []
    raw_parts = bounded.split(",", _MAX_ACCEPT_LANGUAGE_PARTS)[:_MAX_ACCEPT_LANGUAGE_PARTS]
    for index, raw_part in enumerate(raw_parts):
        part = raw_part.strip()
        if not part:
            continue
        segments = part.split(";", _MAX_ACCEPT_LANGUAGE_PARAMS)[:_MAX_ACCEPT_LANGUAGE_PARAMS]
        tag_part = segments[0].strip()
        lang = parse_language_tag(tag_part)
        if lang is None:
            continue
        quality = 1.0
        for raw_param in segments[1:]:
            param = raw_param.strip()
            if param.lower().startswith("q="):
                raw_q = param[2:].strip()
                quality = float(raw_q) if _QVALUE_RE.match(raw_q) else 0.0
                break
        if quality <= 0.0 or quality > 1.0:
            continue
        candidates.append((quality, -index, lang))

    if not candidates:
        return None
    candidates.sort(reverse=True)
    return candidates[0][2]


def _clamp_supported(lang: Language) -> Language:
    """Restrict ``lang`` to the active deployment brand's supported languages."""
    from myntos.ext import brand

    supported = brand().supported_languages
    return lang if lang in supported else DEFAULT_LANGUAGE


def _get_header_ci(headers: Mapping[str, str], name: str) -> str | None:
    """Case-insensitive header lookup supporting both Starlette ``Headers`` and plain dicts."""
    direct = headers.get(name)
    if direct is not None or isinstance(headers, Headers):
        return direct
    target = name.lower()
    for key, val in headers.items():
        if key.lower() == target:
            return val
    return None


def resolve_request_language_from_headers(headers: Mapping[str, str]) -> tuple[Language, bool]:
    """Return ``(language, was_explicit_header)`` from HTTP headers."""
    explicit = parse_language_tag(_get_header_ci(headers, "X-Myntos-Language"))
    if explicit is not None:
        return _clamp_supported(explicit), True
    from_accept = parse_accept_language(_get_header_ci(headers, "Accept-Language"))
    if from_accept is not None:
        return _clamp_supported(from_accept), True
    return DEFAULT_LANGUAGE, False


def current_language() -> Language:
    """The active language for the current async task / HTTP request."""
    return _clamp_supported(_current_lang.get())


def set_language_from_user(preferred_language: str | None) -> None:
    """Apply the signed-in user's saved preference if no request header overrode it."""
    if _explicit_header.get():
        return
    parsed = parse_language_tag(preferred_language)
    if parsed is not None:
        _current_lang.set(_clamp_supported(parsed))


def is_english(language: Language | str | None = None) -> bool:
    """Return True when ``language`` (or the active request language) is English."""
    if language is None:
        return current_language() == "en"
    parsed = parse_language_tag(language)
    return parsed is not None and _clamp_supported(parsed) == "en"


def pick_language(
    explicit: str | None = None,
    *,
    user_language: str | None = None,
) -> Language:
    """Choose the effective language from an explicit arg, request context, or user default."""
    if explicit is not None:
        parsed = parse_language_tag(explicit)
        if parsed is not None:
            return _clamp_supported(parsed)
    if _explicit_header.get():
        return _clamp_supported(_current_lang.get())
    if user_language is not None:
        parsed_user = parse_language_tag(user_language)
        if parsed_user is not None:
            return _clamp_supported(parsed_user)
    return _clamp_supported(_current_lang.get())


class RequestLanguageMiddleware:
    """Pure ASGI middleware binding request language headers into contextvars.

    Pure ASGI (rather than Starlette's ``BaseHTTPMiddleware``) avoids spawning
    a per-request task group and avoids raising ``RuntimeError("No response
    returned.")`` when an inner handler or ``UnhandledErrorMiddleware`` returns
    cleanly on ``ClientDisconnect``.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        lang, explicit = resolve_request_language_from_headers(Headers(scope=scope))
        lang_token = _current_lang.set(lang)
        explicit_token = _explicit_header.set(explicit)
        try:
            await self.app(scope, receive, send)
        finally:
            _current_lang.reset(lang_token)
            _explicit_header.reset(explicit_token)

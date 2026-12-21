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

from collections.abc import Mapping
from contextvars import ContextVar
from typing import Literal

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

Language = Literal["nb", "en"]

DEFAULT_LANGUAGE: Language = "nb"
SUPPORTED_LANGUAGES: tuple[Language, ...] = ("nb", "en")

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
    primary = value.strip().lower().replace("_", "-").split("-", 1)[0]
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
    if not header or not header.strip():
        return None

    candidates: list[tuple[float, int, Language]] = []
    for index, raw_part in enumerate(header.split(",")):
        part = raw_part.strip()
        if not part:
            continue
        tag_part, *params = [segment.strip() for segment in part.split(";")]
        lang = parse_language_tag(tag_part)
        if lang is None:
            continue
        quality = 1.0
        for param in params:
            if param.lower().startswith("q="):
                try:
                    quality = float(param[2:].strip())
                except ValueError:
                    quality = 0.0
                break
        if quality <= 0.0:
            continue
        candidates.append((min(quality, 1.0), -index, lang))

    if not candidates:
        return None
    candidates.sort(reverse=True)
    return candidates[0][2]


def _clamp_supported(lang: Language) -> Language:
    """Restrict ``lang`` to the active deployment brand's supported languages."""
    from myntos.ext import brand

    supported = brand().supported_languages
    return lang if lang in supported else DEFAULT_LANGUAGE


def resolve_request_language_from_headers(headers: Mapping[str, str]) -> tuple[Language, bool]:
    """Return ``(language, was_explicit_header)`` from HTTP headers."""
    explicit = parse_language_tag(headers.get("X-Myntos-Language"))
    if explicit is not None:
        return _clamp_supported(explicit), True
    from_accept = parse_accept_language(headers.get("Accept-Language"))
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

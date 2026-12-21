"""Coarse zero-PII client channel context (``"web"`` vs ``"app"``) per HTTP request.

Allows downstream services (such as anonymous AI question logging and in-app
assistant prompts) to distinguish native mobile app requests from browser/web
requests without ever storing raw ``User-Agent`` strings, OS versions, or device
fingerprints.

Detection order:
1. Explicit ``X-Myntos-Client`` header (``mobile_app``, ``app``, ``mobile``,
   ``ios``, or ``android`` -> ``"app"``).
2. First-party native mobile app ``User-Agent`` classified as ``"mobile_app"``
   by :func:`myntos.auth.devices.client_class` (so existing app binaries are
   recognised immediately without waiting for a client update).
3. Default ``"web"``.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextvars import ContextVar
from typing import Literal

from fastapi import Request
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from myntos.auth.devices import client_class

ClientSource = Literal["web", "app"]

DEFAULT_CLIENT_SOURCE: ClientSource = "web"
CLIENT_HEADER = "X-Myntos-Client"

_APP_HEADER_VALUES: frozenset[str] = frozenset({"app", "mobile", "mobile_app", "ios", "android"})

_current_client: ContextVar[ClientSource] = ContextVar(
    "myntos_request_client_source", default=DEFAULT_CLIENT_SOURCE
)


def normalize_client_source(value: str | None) -> ClientSource:
    """Coerce an arbitrary client tag to ``"app"`` or ``"web"``."""
    if not value:
        return DEFAULT_CLIENT_SOURCE
    cleaned = value.strip().lower()
    if cleaned in _APP_HEADER_VALUES:
        return "app"
    return DEFAULT_CLIENT_SOURCE


def resolve_request_client_from_headers(headers: Mapping[str, str]) -> ClientSource:
    """Resolve ``"app"`` or ``"web"`` from HTTP request headers without retaining raw UAs."""
    explicit = headers.get(CLIENT_HEADER)
    if explicit and explicit.strip():
        if explicit.strip().lower() in _APP_HEADER_VALUES:
            return "app"
        return DEFAULT_CLIENT_SOURCE
    if client_class(headers.get("User-Agent")) == "mobile_app":
        return "app"
    return DEFAULT_CLIENT_SOURCE


def resolve_request_client(request: Request) -> ClientSource:
    """Resolve ``"app"`` or ``"web"`` from a FastAPI :class:`Request`."""
    return resolve_request_client_from_headers(request.headers)


def current_client_source() -> ClientSource:
    """The active coarse client channel (``"web"`` or ``"app"``) for this async task."""
    return _current_client.get()


def is_mobile_app_request() -> bool:
    """Return True when the active request originated from a native mobile app."""
    return current_client_source() == "app"


class RequestClientMiddleware:
    """Pure ASGI middleware binding the coarse client source into a contextvar."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        source = resolve_request_client_from_headers(Headers(scope=scope))
        token = _current_client.set(source)
        try:
            await self.app(scope, receive, send)
        finally:
            _current_client.reset(token)

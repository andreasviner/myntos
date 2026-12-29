"""Credentials resolution, OAuth2 token cache/exchange, and test monkeypatch seams for Ademico."""

from __future__ import annotations

import asyncio
import hashlib
import math
import sys
import time
from typing import Literal
from weakref import WeakKeyDictionary

import httpx
from pydantic import SecretStr

from myntos.core.config import get_settings
from myntos.integrations._http_safety import ResponseTooLargeError, send_bounded_request

from .types import (
    _GET_RETRY_DELAY,
    _HTTP_TIMEOUT,
    _OAUTH2_EXPIRY_MARGIN_SECONDS,
    _TRANSIENT_GET_STATUSES,
    DEFAULT_BASIC_API_BASE_URL,
    DEFAULT_OAUTH2_API_BASE_URL,
    AdemicoUnavailableError,
    _BasicCredentials,
    _CachedOAuth2Token,
    _OAuth2Credentials,
    logger,
)

_cached_oauth2_token: _CachedOAuth2Token | None = None
_token_locks: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = WeakKeyDictionary()
_MAX_TOKEN_RESPONSE_BYTES = 256 * 1024
_MAX_OAUTH2_TTL_SECONDS = 86400.0


def _monotonic() -> float:
    """Monotonic clock seam so tests can expire cached OAuth2 tokens deterministically."""
    return time.monotonic()


def _client(timeout: httpx.Timeout = _HTTP_TIMEOUT) -> httpx.AsyncClient:
    """The HTTP client. A function so tests can hand in a mock transport."""
    return httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False)


def _pkg_client(timeout: httpx.Timeout = _HTTP_TIMEOUT) -> httpx.AsyncClient:
    """Resolve ``_client`` via the package namespace for test monkeypatches."""
    pkg = sys.modules.get("myntos.integrations.ademico")
    fn = getattr(pkg, "_client", _client)
    client: httpx.AsyncClient = fn(timeout)
    return client


def _pkg_monotonic() -> float:
    """Resolve ``_monotonic`` via the package namespace for test monkeypatches."""
    pkg = sys.modules.get("myntos.integrations.ademico")
    fn = getattr(pkg, "_monotonic", _monotonic)
    return float(fn())


def _pkg_get_retry_delay() -> float:
    """Resolve ``_GET_RETRY_DELAY`` via the package namespace for test monkeypatches."""
    pkg = sys.modules.get("myntos.integrations.ademico")
    return float(getattr(pkg, "_GET_RETRY_DELAY", _GET_RETRY_DELAY))


def _token_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _token_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _token_locks[loop] = lock
    return lock


def reset_token_cache() -> None:
    """Clear the in-memory OAuth2 access token cache (for tests)."""
    global _cached_oauth2_token
    _cached_oauth2_token = None


def _secret(value: SecretStr | None) -> str | None:
    if value is None:
        return None
    text = value.get_secret_value().strip()
    return text or None


def _auth_config() -> _OAuth2Credentials | _BasicCredentials | None:
    """Resolve active Ademico credentials, preferring OAuth2 over Basic Auth.

    A blank variable in ``.env`` is how a deployment or test suite turns
    Peppol off, so half-filled credentials must never reach the live gateway.
    Half-configured OAuth2 (client id without secret, or vice versa) fails
    closed rather than silently falling back to legacy Basic Auth.
    """
    settings = get_settings()
    token = _secret(settings.ademico_token)
    if token is None:
        return None
    client_id = (settings.ademico_client_id or "").strip()
    client_secret = _secret(settings.ademico_client_secret)
    if client_id or client_secret is not None:
        token_url = (settings.ademico_oauth2_token_url or "").strip()
        if not client_id or client_secret is None or not token_url:
            return None
        scope = (settings.ademico_oauth2_scope or "").strip()
        return _OAuth2Credentials(
            client_id=client_id,
            client_secret=client_secret,
            token=token,
            token_url=token_url,
            scope=scope,
        )
    user = (settings.ademico_user or "").strip()
    password = _secret(settings.ademico_password)
    if not user or password is None:
        return None
    return _BasicCredentials(user=user, password=password, token=token)


def is_configured() -> bool:
    """Whether this deployment has Ademico credentials configured."""
    return _auth_config() is not None


def auth_mode() -> Literal["oauth2", "basic"] | None:
    """Which Ademico authentication scheme is active, or ``None`` if unconfigured."""
    active = _auth_config()
    if isinstance(active, _OAuth2Credentials):
        return "oauth2"
    if isinstance(active, _BasicCredentials):
        return "basic"
    return None


def api_base_url(auth: _OAuth2Credentials | _BasicCredentials | None = None) -> str:
    """Resolved Ademico API base URL for the active authentication mode."""
    settings = get_settings()
    explicit = (settings.ademico_api_base_url or "").strip()
    if explicit:
        return explicit.rstrip("/")
    active = auth if auth is not None else _auth_config()
    if isinstance(active, _OAuth2Credentials):
        return DEFAULT_OAUTH2_API_BASE_URL
    return DEFAULT_BASIC_API_BASE_URL


def _error_code_from_response(response: httpx.Response) -> str:
    """Return a static RFC 6749 error code from a failure response without logging body text."""
    try:
        payload: object = response.json()
    except (ValueError, RecursionError):
        return "unreadable_body"
    if not isinstance(payload, dict):
        return "unexpected_body"
    raw_error = payload.get("error")
    if not isinstance(raw_error, str):
        return "unknown_error"
    match raw_error.strip().lower():
        case "invalid_request":
            return "invalid_request"
        case "invalid_client":
            return "invalid_client"
        case "invalid_grant":
            return "invalid_grant"
        case "unauthorized_client":
            return "unauthorized_client"
        case "unsupported_grant_type":
            return "unsupported_grant_type"
        case "invalid_scope":
            return "invalid_scope"
        case "access_denied":
            return "access_denied"
        case "server_error":
            return "server_error"
        case "temporarily_unavailable":
            return "temporarily_unavailable"
        case _:
            return "unknown_error"


async def _fetch_oauth2_token(creds: _OAuth2Credentials) -> tuple[str, float]:
    """Request a fresh OAuth2 JWT access token via the client_credentials grant."""
    form: dict[str, str] = {"grant_type": "client_credentials"}
    if creds.scope:
        form["scope"] = creds.scope
    max_attempts = 2
    transient_error: str | None = None
    response: httpx.Response | None = None
    for attempt in range(max_attempts):
        try:
            async with _pkg_client(_HTTP_TIMEOUT) as client:
                response = await send_bounded_request(
                    client,
                    "POST",
                    creds.token_url,
                    max_bytes=_MAX_TOKEN_RESPONSE_BYTES,
                    max_error_bytes=_MAX_TOKEN_RESPONSE_BYTES,
                    data=form,
                    headers={"Accept": "application/json"},
                    auth=httpx.BasicAuth(creds.client_id, creds.client_secret),
                )
            if response.status_code in _TRANSIENT_GET_STATUSES and attempt + 1 < max_attempts:
                transient_error = f"HTTP {response.status_code}"
                logger.warning(
                    "Ademico OAuth2 token endpoint answered transient %s (attempt %d/%d), retrying",
                    transient_error,
                    attempt + 1,
                    max_attempts,
                )
                retry_delay = _pkg_get_retry_delay()
                if retry_delay > 0:
                    await asyncio.sleep(retry_delay)
                continue
            if transient_error is not None and 200 <= response.status_code < 300:
                logger.info(
                    "Ademico OAuth2 token fetch recovered on retry after transient %s",
                    transient_error,
                )
            break
        except ResponseTooLargeError as error:
            logger.error(
                "Ademico OAuth2 token endpoint response exceeded %d bytes (HTTP %d)",
                error.max_bytes,
                error.status_code,
            )
            raise AdemicoUnavailableError(
                "uventet svar fra tilgangspunktet", logged=True
            ) from error
        except (httpx.ConnectTimeout, httpx.ConnectError, httpx.RemoteProtocolError) as error:
            if attempt + 1 < max_attempts:
                transient_error = type(error).__name__
                logger.warning(
                    "Ademico OAuth2 token endpoint hit transient %s (attempt %d/%d), retrying",
                    transient_error,
                    attempt + 1,
                    max_attempts,
                )
                retry_delay = _pkg_get_retry_delay()
                if retry_delay > 0:
                    await asyncio.sleep(retry_delay)
                continue
            logger.error(
                "Ademico OAuth2 token endpoint could not be reached: %s",
                type(error).__name__,
                exc_info=error,
            )
            raise AdemicoUnavailableError(
                "fikk ikke kontakt med tilgangspunktet", logged=True
            ) from error
        except httpx.HTTPError as error:
            logger.error(
                "Ademico OAuth2 token endpoint could not be reached: %s",
                type(error).__name__,
                exc_info=error,
            )
            raise AdemicoUnavailableError(
                "fikk ikke kontakt med tilgangspunktet", logged=True
            ) from error

    if response is None:
        raise AdemicoUnavailableError("fikk ikke kontakt med tilgangspunktet", logged=True)

    if response.status_code in (
        httpx.codes.BAD_REQUEST,
        httpx.codes.UNAUTHORIZED,
        httpx.codes.FORBIDDEN,
    ):
        logger.error(
            "Ademico OAuth2 token endpoint refused credentials with HTTP %d (%s)",
            response.status_code,
            _error_code_from_response(response),
        )
        raise AdemicoUnavailableError(
            "tilgangspunktet godtok ikke nøkkelen til Myntos", logged=True
        )
    if not (200 <= response.status_code < 300):
        logger.error(
            "Ademico OAuth2 token endpoint answered HTTP %d (%s)",
            response.status_code,
            _error_code_from_response(response),
        )
        raise AdemicoUnavailableError("uventet svar fra tilgangspunktet", logged=True)

    try:
        payload: object = response.json()
    except (ValueError, RecursionError) as error:
        logger.error("Ademico OAuth2 token endpoint returned unreadable JSON", exc_info=error)
        raise AdemicoUnavailableError(
            "uventet svarformat fra tilgangspunktet", logged=True
        ) from error
    if not isinstance(payload, dict):
        logger.error(
            "Ademico OAuth2 token endpoint returned unexpected JSON shape (%s)",
            type(payload).__name__,
        )
        raise AdemicoUnavailableError("uventet svarformat fra tilgangspunktet", logged=True)
    access_token = payload.get("access_token")
    stripped_token = access_token.strip() if isinstance(access_token, str) else ""
    if not stripped_token or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in stripped_token):
        logger.error(
            "Ademico OAuth2 token endpoint returned invalid access_token (keys=%s)",
            ",".join(sorted(str(key) for key in payload)[:20]),
        )
        raise AdemicoUnavailableError("uventet svarformat fra tilgangspunktet", logged=True)
    raw_expires = payload.get("expires_in")
    try:
        expires_in = float(raw_expires) if raw_expires is not None else 0.0
    except (TypeError, ValueError):
        expires_in = 0.0
    if isinstance(raw_expires, bool) or not math.isfinite(expires_in) or expires_in <= 0.0:
        expires_in = 0.0
    else:
        expires_in = min(expires_in, _MAX_OAUTH2_TTL_SECONDS)
    usable_seconds = max(expires_in - _OAUTH2_EXPIRY_MARGIN_SECONDS, 0.0)
    return stripped_token, usable_seconds


async def _get_oauth2_token(
    creds: _OAuth2Credentials, *, invalidated_token: str | None = None
) -> str:
    """Return a valid OAuth2 access token, fetching and caching one when needed."""
    global _cached_oauth2_token
    secret_digest = hashlib.sha256(creds.client_secret.encode("utf-8")).hexdigest()
    cache_key = (creds.token_url, creds.client_id, secret_digest, creds.scope)
    cached = _cached_oauth2_token
    if (
        cached is not None
        and cached.cache_key == cache_key
        and cached.access_token != invalidated_token
        and _pkg_monotonic() < cached.usable_until
    ):
        return cached.access_token

    async with _token_lock():
        cached = _cached_oauth2_token
        if (
            cached is not None
            and cached.cache_key == cache_key
            and cached.access_token != invalidated_token
            and _pkg_monotonic() < cached.usable_until
        ):
            return cached.access_token
        if (
            invalidated_token is not None
            and cached is not None
            and cached.access_token == invalidated_token
        ):
            _cached_oauth2_token = None
        access_token, usable_seconds = await _fetch_oauth2_token(creds)
        if usable_seconds > 0.0:
            _cached_oauth2_token = _CachedOAuth2Token(
                cache_key=cache_key,
                access_token=access_token,
                usable_until=_pkg_monotonic() + usable_seconds,
            )
        return access_token

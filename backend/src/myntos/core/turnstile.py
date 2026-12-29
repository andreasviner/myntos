"""Optional Cloudflare Turnstile verification for public auth endpoints.

Turnstile is completely inactive until both ``TURNSTILE_SITE_KEY`` and
``TURNSTILE_SECRET_KEY`` are configured. That keeps self-hosted installations,
development environments, and automated tests friction-free while allowing a
production deployment on Cloudflare to turn on invisible bot protection for
public registration and password-reset forms by setting two environment
variables, with zero frontend rebuilds (``GET /api/v1/auth/providers`` exposes
``turnstile_site_key`` dynamically).

Failure semantics are chosen carefully:
- Missing, blank, or rejected tokens **always fail closed** with
  :class:`~myntos.domain.identity.errors.TurnstileVerificationError` (HTTP 400).
- Transient Cloudflare ``siteverify`` timeouts or 5xx responses **fail open**
  with a WARNING log, because IP rate limits and the outbound mail guard still
  protect the sender domain and a Cloudflare edge blip must not lock real users
  out of password resets.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from myntos.core.config import Settings, get_settings
from myntos.domain.identity.errors import TurnstileVerificationError

logger = logging.getLogger(__name__)

_SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
_HTTP_TIMEOUT = httpx.Timeout(5.0, connect=3.0)
_MAX_TOKEN_LENGTH = 4096


def _client() -> httpx.AsyncClient:
    """Seam for unit tests to substitute an ``httpx.MockTransport``."""
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT, trust_env=False, follow_redirects=False)


def _has_unsafe_form_chars(value: str) -> bool:
    """Return True if ``value`` has control chars, lone surrogates, line seps, or whitespace."""
    return any(
        ord(ch) < 0x20
        or 0x7F <= ord(ch) <= 0x9F
        or 0xD800 <= ord(ch) <= 0xDFFF
        or ch in "\u2028\u2029"
        or ch.isspace()
        for ch in value
    )


async def verify_turnstile(
    token: str | None,
    *,
    remote_ip: str | None = None,
    settings: Settings | None = None,
) -> None:
    """Verify a Cloudflare Turnstile response token when Turnstile is configured.

    No-op when ``settings.turnstile_configured`` is False. Raises
    :class:`TurnstileVerificationError` when verification is active and the
    token is missing, malformed, or refused by Cloudflare.
    """
    cfg = settings if settings is not None else get_settings()
    if not cfg.turnstile_configured:
        return

    cleaned = (token or "").strip()
    if not cleaned or len(cleaned) > _MAX_TOKEN_LENGTH or _has_unsafe_form_chars(cleaned):
        raise TurnstileVerificationError(
            "sikkerhetskontrollen må fullføres før du fortsetter. Prøv igjen."
        )

    assert cfg.turnstile_secret_key is not None  # noqa: S101 - guarded by turnstile_configured
    form: dict[str, str] = {
        "secret": cfg.turnstile_secret_key.get_secret_value().strip(),
        "response": cleaned,
    }
    clean_ip = (remote_ip or "").strip()
    if clean_ip and not _has_unsafe_form_chars(clean_ip):
        form["remoteip"] = clean_ip

    try:
        async with _client() as client:
            response = await client.post(_SITEVERIFY_URL, data=form)
    except httpx.HTTPError as exc:
        logger.warning(
            "Cloudflare Turnstile verification unreachable (%s); failing open",
            type(exc).__name__,
        )
        return

    if response.status_code >= 500:
        logger.warning(
            "Cloudflare Turnstile returned HTTP %d; failing open",
            response.status_code,
        )
        return

    try:
        body: Any = response.json()
    except ValueError:
        if 400 <= response.status_code < 500:
            logger.warning(
                "Cloudflare Turnstile returned non-JSON HTTP %d; failing closed",
                response.status_code,
            )
            raise TurnstileVerificationError(
                "sikkerhetskontrollen kunne ikke bekreftes. Last inn siden på nytt og prøv igjen."
            ) from None
        logger.warning("Cloudflare Turnstile returned unreadable JSON; failing open")
        return

    if not isinstance(body, dict) or body.get("success") is not True:
        codes = body.get("error-codes") if isinstance(body, dict) else None
        logger.warning("Cloudflare Turnstile verification refused (codes=%s)", codes)
        raise TurnstileVerificationError(
            "sikkerhetskontrollen kunne ikke bekreftes. Last inn siden på nytt og prøv igjen."
        )

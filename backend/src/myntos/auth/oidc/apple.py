"""Native Sign in with Apple ID-token verification for the Myntos mobile app.

On iOS, ``ASAuthorizationAppleIDProvider`` (via ``expo-apple-authentication``)
authenticates the user directly with Apple and returns a signed RS256 OIDC
``identityToken`` JWT plus the user's ``fullName`` on the very first sign-in.

This module verifies that JWT against Apple's published JWKS before trusting a
single claim:

- Signature verified with RS256 against Apple's key set (cached for 1 hour,
  refetched once on unknown ``kid`` for zero-downtime key rotation).
- ``iss`` must equal ``https://appleid.apple.com``.
- ``aud`` must equal the configured iOS bundle identifier (``no.myntos.app``).
- ``exp``, ``iat``, ``sub`` are required and validated.
- ``nonce`` must constant-time match ``sha256(raw_nonce).hexdigest()`` so an
  intercepted identity token cannot be replayed without the client's raw nonce.
- Apple encodes ``email_verified`` as either boolean ``true`` or string
  ``"true"``; anything else counts as unverified.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import jwt
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ec import EllipticCurvePrivateKey

from myntos.auth.oidc import client as oidc_client
from myntos.auth.oidc.client import (
    OidcError,
    OidcProfile,
    ProviderMisconfiguredError,
    clean_oidc_email,
    clean_oidc_name,
    clean_oidc_subject,
)
from myntos.core import brand as core_brand
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.integrations._http_safety import ResponseTooLargeError, send_bounded_request

logger = logging.getLogger(__name__)

_JWKS_TTL = timedelta(hours=1)
_JWKS_REFRESH_COOLDOWN_SECONDS = 60.0
_APPLE_CLIENT_SECRET_TTL = timedelta(minutes=5)


def load_apple_private_key(
    *, key_material: str | None = None, key_file: Path | None = None
) -> EllipticCurvePrivateKey:
    """Load the ES256 (.p8 PEM) Sign in with Apple private key."""
    raw: bytes
    if key_material and key_material.strip():
        # Support literal \n in single-line .env values as well as multiline PEM.
        raw = key_material.strip().replace("\\n", "\n").encode("utf-8")
    elif key_file is not None:
        try:
            raw = key_file.read_bytes()
        except OSError as error:
            raise ProviderMisconfiguredError(
                f"could not read Apple Sign-In private key file: {error}"
            ) from error
    else:
        raise ProviderMisconfiguredError("Apple Sign-In private key is not configured")

    try:
        loaded = serialization.load_pem_private_key(raw, password=None)
    except (ValueError, TypeError, UnsupportedAlgorithm) as error:
        raise ProviderMisconfiguredError(
            f"Apple Sign-In private key is not a usable unencrypted PEM key: {error}"
        ) from error
    if not isinstance(loaded, EllipticCurvePrivateKey) or not isinstance(
        loaded.curve, ec.SECP256R1
    ):
        raise ProviderMisconfiguredError("Apple Sign-In private key must be an ECDSA P-256 key")
    return loaded


def make_apple_client_secret(
    *,
    team_id: str,
    client_id: str,
    key_id: str,
    private_key: EllipticCurvePrivateKey,
    audience: str = "https://appleid.apple.com",
) -> str:
    """Mint a short-lived ES256 ``client_secret`` JWT for Apple's token endpoint."""
    now = utc_now()
    payload = {
        "iss": team_id,
        "iat": int(now.timestamp()),
        "exp": int((now + _APPLE_CLIENT_SECRET_TTL).timestamp()),
        "aud": audience,
        "sub": client_id,
    }
    return jwt.encode(
        payload,
        private_key,
        algorithm="ES256",
        headers={"kid": key_id, "alg": "ES256"},
    )


def _is_apple_email_verified(value: object) -> bool:
    """Apple encodes ``email_verified`` as boolean ``true`` or string ``"true"``."""
    return value is True or value == "true"


def _clean_apple_name(raw: str | None) -> str | None:
    """Strip C0/C1/DEL control chars, Unicode line breaks, and collapse whitespace."""
    return clean_oidc_name(raw)


def apple_profile(claims: dict[str, Any]) -> OidcProfile:
    """Extract an :class:`OidcProfile` from an Apple web or native ``id_token``."""
    subject = clean_oidc_subject(claims.get("sub"), label="Apple id_token")
    email = clean_oidc_email(claims.get("email"))
    email_verified = email is not None and _is_apple_email_verified(claims.get("email_verified"))
    return OidcProfile(
        subject=subject,
        email=email,
        email_verified=email_verified,
        full_name=None,
    )


def parse_apple_form_user(raw_user: str | None) -> str | None:
    """Extract the user's full name from Apple's first-login ``form_post`` ``user`` JSON."""
    if not raw_user or not raw_user.strip():
        return None
    try:
        parsed: Any = json.loads(raw_user)
    except (ValueError, RecursionError):
        return None
    if not isinstance(parsed, dict):
        return None
    name_obj = parsed.get("name")
    if not isinstance(name_obj, dict):
        return None
    parts = [
        cleaned
        for part in (name_obj.get("firstName"), name_obj.get("lastName"))
        if isinstance(part, str) and (cleaned := _clean_apple_name(part)) is not None
    ]
    if not parts:
        return None
    return " ".join(parts)[:255]


class AppleIdentityVerifier:
    """Verifies Apple native ``identityToken`` JWTs using Apple's cached JWKS."""

    def __init__(
        self,
        *,
        audience: str,
        issuer: str = "https://appleid.apple.com",
        jwks_url: str = "https://appleid.apple.com/auth/keys",
    ) -> None:
        self._audience = audience
        self._issuer = issuer
        self._jwks_url = jwks_url
        self._jwks: dict[str, Any] | None = None
        self._jwks_fetched_at = utc_now() - _JWKS_TTL
        self._last_forced_jwks_refresh: float | None = None

    async def _get_jwks(self, *, refresh: bool = False) -> dict[str, Any]:
        now = utc_now()
        if self._jwks is not None and not refresh and now - self._jwks_fetched_at < _JWKS_TTL:
            return self._jwks
        if refresh and self._jwks is not None:
            mono_now = time.monotonic()
            if (
                self._last_forced_jwks_refresh is not None
                and (mono_now - self._last_forced_jwks_refresh) < _JWKS_REFRESH_COOLDOWN_SECONDS
            ):
                return self._jwks
            self._last_forced_jwks_refresh = mono_now
        can_reuse_stale = (
            not refresh
            and self._jwks is not None
            and now - self._jwks_fetched_at < oidc_client._STALE_FALLBACK_TTL
        )
        last_error: httpx.HTTPError | None = None
        response: httpx.Response | None = None
        for attempt in range(1, oidc_client._TRANSIENT_MAX_ATTEMPTS + 1):
            try:
                async with oidc_client._http() as http:
                    response = await send_bounded_request(
                        http,
                        "GET",
                        self._jwks_url,
                        max_bytes=oidc_client._MAX_RESPONSE_BYTES,
                        max_error_bytes=oidc_client._MAX_RESPONSE_BYTES,
                    )
                break
            except ResponseTooLargeError as error:
                if can_reuse_stale and self._jwks is not None:
                    logger.warning(
                        "Apple JWKS refresh exceeded %d bytes; reusing cached JWKS",
                        error.max_bytes,
                    )
                    return self._jwks
                logger.error(
                    "Apple JWKS response exceeded %d bytes (HTTP %d)",
                    error.max_bytes,
                    error.status_code,
                )
                raise OidcError("Apple key set was too large") from error
            except httpx.TransportError as error:
                last_error = error
                if attempt < oidc_client._TRANSIENT_MAX_ATTEMPTS:
                    logger.warning(
                        "Apple JWKS fetch failed (%s); retrying once",
                        type(error).__name__,
                    )
                    if oidc_client._RETRY_BACKOFF_SECONDS > 0:
                        await asyncio.sleep(oidc_client._RETRY_BACKOFF_SECONDS)
                    continue
                if can_reuse_stale and self._jwks is not None:
                    logger.warning("Apple JWKS refresh failed; reusing cached JWKS")
                    return self._jwks
                logger.error("Apple JWKS fetch failed: %s", type(error).__name__, exc_info=error)
                raise OidcError("could not reach Apple for its key set") from error
            except httpx.HTTPError as error:
                if can_reuse_stale and self._jwks is not None:
                    logger.warning("Apple JWKS refresh failed; reusing cached JWKS")
                    return self._jwks
                logger.error("Apple JWKS fetch failed: %s", type(error).__name__, exc_info=error)
                raise OidcError("could not reach Apple for its key set") from error
        if response is None:  # pragma: no cover - loop always sets response or raises
            raise OidcError("could not reach Apple for its key set") from last_error
        if response.status_code != httpx.codes.OK:
            if can_reuse_stale and self._jwks is not None:
                logger.warning(
                    "Apple JWKS refresh answered HTTP %d; reusing cached JWKS",
                    response.status_code,
                )
                return self._jwks
            logger.error("Apple JWKS returned HTTP %d", response.status_code)
            raise OidcError(f"could not read Apple key set ({response.status_code})")
        try:
            document: Any = response.json()
        except ValueError as error:
            if can_reuse_stale and self._jwks is not None:
                logger.warning("Apple JWKS refresh returned invalid JSON; reusing cached JWKS")
                return self._jwks
            raise OidcError("Apple key set was not valid JSON") from error
        if not isinstance(document, dict) or not isinstance(document.get("keys"), list):
            if can_reuse_stale and self._jwks is not None:
                logger.warning("Apple JWKS refresh had unexpected shape; reusing cached JWKS")
                return self._jwks
            raise OidcError("Apple key set had an unexpected shape")
        self._jwks = document
        self._jwks_fetched_at = now
        return document

    @staticmethod
    def _find_key(jwks: dict[str, Any], key_id: str) -> jwt.PyJWK | None:
        raw_keys = jwks.get("keys")
        if not isinstance(raw_keys, list):
            raise OidcError("Apple key set is malformed")
        for raw_key in raw_keys:
            if not isinstance(raw_key, dict) or raw_key.get("kid") != key_id:
                continue
            use = raw_key.get("use")
            if use is not None and use != "sig":
                continue
            if raw_key.get("kty") != "RSA":
                continue
            alg = raw_key.get("alg")
            if alg is not None and alg != "RS256":
                continue
            key_ops = raw_key.get("key_ops")
            if key_ops is not None and (not isinstance(key_ops, list) or "verify" not in key_ops):
                continue
            try:
                return jwt.PyJWK.from_dict(raw_key)
            except (jwt.PyJWTError, ValueError, TypeError) as error:
                raise OidcError("Apple published an unreadable JWK") from error
        return None

    async def verify(
        self,
        *,
        identity_token: str,
        raw_nonce: str,
        full_name: str | None = None,
    ) -> OidcProfile:
        """Verify an Apple ``identityToken`` and return its :class:`OidcProfile`."""
        if not raw_nonce or not raw_nonce.strip():
            raise OidcError("Apple identity_token requires a non-empty nonce")
        try:
            header = jwt.get_unverified_header(identity_token)
            key_id = header.get("kid")
        except jwt.PyJWTError as error:
            raise OidcError("Apple identity_token is not a well-formed JWT") from error
        if not isinstance(key_id, str) or not key_id.strip():
            raise OidcError("Apple identity_token header has no key id")

        signing_key = self._find_key(await self._get_jwks(), key_id)
        if signing_key is None:
            signing_key = self._find_key(await self._get_jwks(refresh=True), key_id)
        if signing_key is None:
            raise OidcError("Apple identity_token was signed with an unknown key")

        try:
            claims: dict[str, Any] = jwt.decode(
                identity_token,
                key=signing_key.key,
                algorithms=["RS256"],
                audience=self._audience,
                issuer=self._issuer,
                options={"require": ["exp", "iat", "aud", "iss", "sub"]},
            )
        except (jwt.PyJWTError, TypeError, ValueError) as error:
            raise OidcError(f"Apple identity_token failed verification: {error}") from error

        aud = claims.get("aud")
        azp = claims.get("azp")
        if isinstance(aud, list) and len(aud) > 1 and azp != self._audience:
            raise OidcError("Apple identity_token azp does not match this app")
        if azp is not None and azp != self._audience:
            raise OidcError("Apple identity_token azp does not match this app")

        token_nonce = claims.get("nonce")
        expected_nonce = hashlib.sha256(raw_nonce.encode("utf-8")).hexdigest()
        if not isinstance(token_nonce, str) or not hmac.compare_digest(
            token_nonce.encode("utf-8"), expected_nonce.encode("utf-8")
        ):
            raise OidcError("Apple identity_token nonce does not match")

        subject = clean_oidc_subject(claims.get("sub"), label="Apple identity_token")
        email = clean_oidc_email(claims.get("email"))
        email_verified = email is not None and _is_apple_email_verified(
            claims.get("email_verified")
        )

        cleaned_name = _clean_apple_name(full_name)
        return OidcProfile(
            subject=subject,
            email=email,
            email_verified=email_verified,
            full_name=cleaned_name,
        )


_VERIFIER: AppleIdentityVerifier | None = None


def get_apple_verifier() -> AppleIdentityVerifier:
    """Return the process-wide Apple native token verifier."""
    global _VERIFIER
    if _VERIFIER is None:
        settings = get_settings()
        audience = (settings.apple_bundle_id or "").strip() or core_brand.mobile_bundle_id()
        _VERIFIER = AppleIdentityVerifier(
            audience=audience,
            issuer=settings.apple_issuer.strip(),
            jwks_url=settings.apple_jwks_url.strip(),
        )
    return _VERIFIER


def reset_apple_verifier() -> None:
    """Drop the cached Apple verifier (for tests)."""
    global _VERIFIER
    _VERIFIER = None

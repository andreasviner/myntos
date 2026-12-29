"""A provider-agnostic OpenID Connect client.

One flow, several providers. The differences between Google, Microsoft and the
BankID broker are data (scopes, extra authorization parameters, how the issuer
is checked, which claims carry the email, whether there is an email at all)
and live in :mod:`.providers`. The protocol itself is here, once.

The flow, and why each piece is there:

1. ``/auth/{provider}/start`` sends the browser to the provider's authorization
   endpoint with a ``state`` (ties the callback to the request that began it),
   a ``nonce`` (ties the returned ID token to that same request) and a PKCE
   challenge (makes an intercepted authorization code useless without the
   verifier). All three are stored in
   :class:`~myntos.domain.identity.models.OAuthLoginAttempt`.
2. The provider redirects back with a code; the backend exchanges it for tokens
   over TLS, authenticating as the client: with a ``private_key_jwt``
   assertion when a key is configured (the BankID broker recommends it, and no
   secret then exists to leak), with the client secret otherwise.
3. The ID token's signature, issuer, audience, expiry and nonce are all
   verified before a single claim is trusted.

Step 3 is arguably redundant: the token came straight from the token endpoint
over an authenticated TLS connection, and OIDC Core §3.1.3.7 permits skipping
signature verification in exactly that case. It is done anyway, because the
nonce still has to be checked, the code is the same either way, and "we trusted
this token because of how it arrived" is a comment that stops being true the
first time someone reuses this function elsewhere.

Endpoint URLs come from each provider's discovery document rather than being
hardcoded, and signing keys from the ``jwks_uri`` in it. Providers rotate those
keys, so an unknown key id triggers exactly one refetch before the token is
rejected.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import logging
import math
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt
from pydantic import EmailStr, TypeAdapter, ValidationError

from myntos.auth.signing_keys import SigningKey, client_assertion
from myntos.core.clock import utc_now
from myntos.integrations._http_safety import (
    ResponseTooLargeError,
    normalize_discovery_endpoint_url,
    send_bounded_request,
)

logger = logging.getLogger(__name__)

# Discovery documents and key sets are stable for hours and every provider asks
# that they be cached. An hour keeps key rotation cheap without hammering them
# on every login. When a refresh hits a brief provider or CDN edge outage, a
# previously fetched document may be reused for up to 24 hours rather than
# locking users out; forced JWKS refreshes on an unknown key id never reuse
# stale data.
_METADATA_TTL = timedelta(hours=1)
_JWKS_TTL = timedelta(hours=1)
_JWKS_REFRESH_COOLDOWN_SECONDS = 60.0
_STALE_FALLBACK_TTL = timedelta(hours=24)

# Split connect vs read timeout so two attempts (initial + one transient retry)
# still complete within ~10 seconds instead of stalling a sign-in redirect.
_HTTP_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
_MAX_RESPONSE_BYTES = 1 * 1024 * 1024
_TRANSIENT_MAX_ATTEMPTS = 2
_RETRY_BACKOFF_SECONDS = 0.25
_MAX_OIDC_SUBJECT_LENGTH = 255
_MAX_OIDC_EMAIL_LENGTH = 320
_MAX_OIDC_NAME_LENGTH = 255
_EMAIL_ADAPTER: TypeAdapter[EmailStr] = TypeAdapter(EmailStr)

_CLIENT_ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"


def _http() -> httpx.AsyncClient:
    """The HTTP client one request to a provider runs on.

    Its own function for the reason the ID-porten client has one: it is the
    seam a test replaces with a stub broker, so the whole flow (discovery, key
    set, token request, signature) runs for real against it.
    """
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT, trust_env=False, follow_redirects=False)


class OidcError(Exception):
    """Any failure in a federated sign-in flow."""


class ProviderNotConfiguredError(OidcError):
    """Sign-in was attempted with a provider this deployment has not set up."""


class ProviderMisconfiguredError(ProviderNotConfiguredError):
    """Sign-in provider credentials are set, but invalid or unreadable."""


@dataclass(frozen=True)
class OidcProfile:
    """The claims we take from a verified ID token.

    ``email_verified`` is load-bearing rather than informational: it decides
    whether this identity may be attached to an **existing** Myntos account.
    See :func:`myntos.domain.identity.service.sign_in_with_provider`.

    Providers differ on how they say it, and one of them (Microsoft) does not
    say it at all unless configured to, which is why deriving this value is
    each provider's own job in :mod:`.providers`, and why every one of them
    treats absence as *not verified*.

    ``email`` is ``None`` for a provider that identifies a person without
    knowing how to reach them (BankID). Such a profile can never be matched to
    an account by address, verified or not; see
    :attr:`ProviderConfig.asserts_email`.
    """

    subject: str
    email: str | None
    email_verified: bool
    full_name: str | None


@dataclass(frozen=True)
class PkcePair:
    """A PKCE verifier and its S256 challenge (RFC 7636)."""

    verifier: str
    challenge: str


def new_pkce_pair() -> PkcePair:
    """Generate a fresh PKCE verifier/challenge pair."""
    verifier = _b64url(secrets.token_bytes(32))
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    return PkcePair(verifier=verifier, challenge=challenge)


def _b64url(raw: bytes) -> str:
    """Base64url without padding, as every OAuth/JOSE spec requires."""
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _has_control_chars(value: str) -> bool:
    """Whether ``value`` contains ASCII C0/DEL, C1 control chars, or Unicode line breaks."""
    return any(
        ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F or ch in "\u0085\u2028\u2029" for ch in value
    )


def clean_oidc_subject(raw: object, *, label: str = "id_token") -> str:
    """Validate an OIDC ``sub`` claim against ``UserIdentity.subject`` bounds and control chars."""
    if not isinstance(raw, str):
        raise OidcError(f"{label} carries no usable 'sub' claim")
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > _MAX_OIDC_SUBJECT_LENGTH or _has_control_chars(cleaned):
        raise OidcError(f"{label} carries no usable 'sub' claim")
    return cleaned


def clean_oidc_name(raw: object) -> str | None:
    """Strip C0/C1/DEL control chars and Unicode line breaks from OIDC name claims."""
    if not isinstance(raw, str):
        return None
    sanitized = "".join(
        " " if (ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F or ch in "\u0085\u2028\u2029") else ch
        for ch in raw
    )
    cleaned = " ".join(sanitized.split()).strip()[:_MAX_OIDC_NAME_LENGTH]
    return cleaned or None


def clean_oidc_email(raw: object) -> str | None:
    """Validate an OIDC email claim against DB bounds, control chars, and RFC email syntax.

    Protects multi-tenant OIDC flows (such as Microsoft Entra ``common``) from
    storing malformed, control-character-bearing, oversized (> 320 chars),
    header-injection-shaped, or reserved-domain (``.invalid`` / ``.test`` /
    ``.local``) addresses on ``app_user`` that would break downstream
    ``EmailStr`` responses and mail delivery.
    """
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if (
        not cleaned
        or len(cleaned) > _MAX_OIDC_EMAIL_LENGTH
        or _has_control_chars(cleaned)
        or any(ch.isspace() for ch in cleaned)
        or cleaned.count("@") != 1
    ):
        return None
    local, domain = cleaned.split("@", 1)
    if not local or len(local) > 64 or not domain or len(domain) > 253:
        return None
    lowered_domain = domain.lower()
    if lowered_domain == "invalid" or lowered_domain.endswith(".invalid"):
        return None
    try:
        _EMAIL_ADAPTER.validate_python(cleaned)
    except ValidationError:
        return None
    return cleaned


def default_profile(claims: dict[str, Any]) -> OidcProfile:
    """Read a profile from the standard OIDC claims.

    Used by providers that emit ``email`` and ``email_verified`` the way the
    specification describes. A missing ``email_verified`` reads as **false**;
    treating "the provider said nothing" as "the provider vouched for it" is
    the whole account-takeover bug.
    """
    subject = clean_oidc_subject(claims.get("sub"))
    email = clean_oidc_email(claims.get("email"))
    if email is None:
        raise OidcError("id_token is missing 'sub' or 'email'")
    return OidcProfile(
        subject=subject,
        email=email,
        email_verified=claims.get("email_verified") is True,
        full_name=clean_oidc_name(claims.get("name")),
    )


def exact_issuer(metadata_issuer: str, claims: dict[str, Any]) -> bool:
    """The ordinary rule: the token's issuer equals the discovered one."""
    return claims.get("iss") == metadata_issuer


@dataclass(frozen=True)
class ProviderConfig:
    """Everything that differs between one OIDC provider and the next."""

    # Stable machine name, used in URLs and stored on user_identity rows.
    code: str
    # What the button says.
    label: str
    scope: str
    client_id: str
    redirect_uri: str
    well_known_url: str
    # The client credential: a static secret, a dynamic secret factory (Sign in
    # with Apple mints a short-lived ES256 JWT per token request), or a signing
    # key for ``private_key_jwt``. At least one is required.
    client_secret: str | None = None
    client_secret_factory: Callable[[], str] | None = None
    signing_key: SigningKey | None = None
    # Provider-specific query parameters on the authorization request.
    authorization_params: dict[str, str] = field(default_factory=dict)
    # Compares the token's issuer against the discovered one. Not always
    # equality: Microsoft's multi-tenant discovery document carries a template.
    issuer_matches: Callable[[str, dict[str, Any]], bool] = exact_issuer
    profile_from: Callable[[dict[str, Any]], OidcProfile] = default_profile
    # Whether this provider says how to reach the person. False for BankID,
    # which says who they are and nothing else; every rule that finds or makes
    # an account by address is then off, and the callback follows
    # myntos.domain.identity.provider_signup instead.
    asserts_email: bool = True
    # Whether to include RFC 7636 PKCE parameters. True for Google, Microsoft,
    # and BankID; False for Sign in with Apple (which does not advertise PKCE
    # and binds authorization codes via state + nonce + ES256 client_secret).
    send_pkce: bool = True

    def __post_init__(self) -> None:
        if (
            self.client_secret is None
            and self.client_secret_factory is None
            and self.signing_key is None
        ):
            raise ProviderMisconfiguredError(
                f"{self.code} has neither a client secret nor a signing key"
            )


class OidcClient:
    """Talks to one provider. One instance per provider; caches discovery and keys."""

    def __init__(self, config: ProviderConfig) -> None:
        self._config = config
        self._metadata: dict[str, Any] | None = None
        self._metadata_fetched_at = utc_now() - _METADATA_TTL
        self._jwks: dict[str, Any] | None = None
        self._jwks_fetched_at = utc_now() - _JWKS_TTL
        self._last_forced_jwks_refresh: float | None = None

    @property
    def code(self) -> str:
        return self._config.code

    @property
    def label(self) -> str:
        return self._config.label

    @property
    def redirect_uri(self) -> str:
        return self._config.redirect_uri

    @property
    def asserts_email(self) -> bool:
        return self._config.asserts_email

    async def _get(self, url: str, what: str, *, log_error: bool = True) -> dict[str, Any]:
        """GET a JSON document from the provider, or raise :class:`OidcError`.

        An unreachable provider is an ``OidcError`` like any other failure, so
        the browser lands back on our page with a marker instead of on a 500.
        Retries once on a fresh HTTP client when a transient transport failure
        (such as a single CDN edge connect timeout) occurs before failing.
        """
        last_error: httpx.HTTPError | None = None
        response: httpx.Response | None = None
        for attempt in range(1, _TRANSIENT_MAX_ATTEMPTS + 1):
            try:
                async with _http() as http:
                    response = await send_bounded_request(
                        http,
                        "GET",
                        url,
                        max_bytes=_MAX_RESPONSE_BYTES,
                        max_error_bytes=_MAX_RESPONSE_BYTES,
                    )
                break
            except ResponseTooLargeError as error:
                if log_error:
                    logger.error(
                        "OIDC provider %s %s response exceeded %d bytes (HTTP %d)",
                        self._config.code,
                        what,
                        error.max_bytes,
                        error.status_code,
                    )
                raise OidcError(f"the {what} for {self._config.code} was too large") from error
            except httpx.TransportError as error:
                last_error = error
                if attempt < _TRANSIENT_MAX_ATTEMPTS:
                    logger.warning(
                        "OIDC provider %s fetch failed for %s (%s); retrying once",
                        self._config.code,
                        what,
                        type(error).__name__,
                    )
                    if _RETRY_BACKOFF_SECONDS > 0:
                        await asyncio.sleep(_RETRY_BACKOFF_SECONDS)
                    continue
                if log_error:
                    logger.error(
                        "OIDC provider %s fetch failed for %s: %s",
                        self._config.code,
                        what,
                        type(error).__name__,
                        exc_info=error,
                    )
                raise OidcError(f"could not reach {self._config.code} for its {what}") from error
            except httpx.HTTPError as error:
                if log_error:
                    logger.error(
                        "OIDC provider %s fetch failed for %s: %s",
                        self._config.code,
                        what,
                        type(error).__name__,
                        exc_info=error,
                    )
                raise OidcError(f"could not reach {self._config.code} for its {what}") from error
        if response is None:  # pragma: no cover - loop always sets response or raises
            raise OidcError(f"could not reach {self._config.code} for its {what}") from last_error
        if response.status_code != httpx.codes.OK:
            if log_error:
                logger.error(
                    "OIDC provider %s answered HTTP %d for %s",
                    self._config.code,
                    response.status_code,
                    what,
                )
            raise OidcError(
                f"could not read the {what} for {self._config.code} ({response.status_code})"
            )
        try:
            document: Any = response.json()
        except ValueError as error:
            if log_error:
                logger.error(
                    "OIDC provider %s returned unreadable JSON for %s",
                    self._config.code,
                    what,
                    exc_info=error,
                )
            raise OidcError(f"the {what} for {self._config.code} was not JSON") from error
        if not isinstance(document, dict):
            if log_error:
                logger.error(
                    "OIDC provider %s returned non-object JSON for %s", self._config.code, what
                )
            raise OidcError(f"the {what} for {self._config.code} was not a JSON object")
        return document

    async def _get_metadata(self, *, log_error: bool = True) -> dict[str, Any]:
        now = utc_now()
        if self._metadata is not None and now - self._metadata_fetched_at < _METADATA_TTL:
            return self._metadata
        can_reuse_stale = (
            self._metadata is not None and now - self._metadata_fetched_at < _STALE_FALLBACK_TTL
        )
        try:
            metadata = await self._get(
                self._config.well_known_url,
                "discovery document",
                log_error=log_error and not can_reuse_stale,
            )
            for required in ("authorization_endpoint", "token_endpoint", "jwks_uri", "issuer"):
                value = metadata.get(required)
                if not isinstance(value, str) or not value.strip():
                    raise OidcError(f"discovery document is missing '{required}'")
            normalized_metadata = dict(metadata)
            for endpoint_field in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
                normalized_url = normalize_discovery_endpoint_url(
                    metadata[endpoint_field], well_known_url=self._config.well_known_url
                )
                if normalized_url is None or "#" in normalized_url:
                    if log_error and not can_reuse_stale:
                        logger.error(
                            "OIDC provider %s discovery document has invalid URL for %s",
                            self._config.code,
                            endpoint_field,
                        )
                    raise OidcError(f"discovery document has invalid '{endpoint_field}'")
                normalized_metadata[endpoint_field] = normalized_url
        except OidcError:
            if can_reuse_stale and self._metadata is not None:
                logger.warning(
                    "OIDC provider %s discovery refresh failed; reusing cached metadata",
                    self._config.code,
                )
                return self._metadata
            raise
        self._metadata = normalized_metadata
        self._metadata_fetched_at = now
        return normalized_metadata

    async def warm_metadata(self) -> bool:
        """Best-effort discovery prefetch used at startup.

        Avoids cold-cache stalls for the first user after a deploy and lets
        the stale-fallback path absorb brief provider edge blips right after
        a restart. Failures log at WARNING only so startup never spams /drift/.
        """
        try:
            await self._get_metadata(log_error=False)
            return True
        except OidcError:
            logger.warning(
                "Could not prefetch OIDC discovery metadata for %s at startup",
                self._config.code,
            )
            return False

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
        metadata = await self._get_metadata()
        can_reuse_stale = (
            not refresh
            and self._jwks is not None
            and now - self._jwks_fetched_at < _STALE_FALLBACK_TTL
        )
        try:
            jwks = await self._get(
                str(metadata["jwks_uri"]),
                "key set",
                log_error=not can_reuse_stale,
            )
            if not isinstance(jwks.get("keys"), list):
                raise OidcError(f"the key set for {self._config.code} had an unexpected shape")
        except OidcError:
            if can_reuse_stale and self._jwks is not None:
                logger.warning(
                    "OIDC provider %s key set refresh failed; reusing cached JWKS",
                    self._config.code,
                )
                return self._jwks
            raise
        self._jwks = jwks
        self._jwks_fetched_at = now
        return jwks

    async def authorization_url(
        self,
        *,
        state: str,
        nonce: str,
        code_challenge: str,
        ui_locales: str | None = None,
        max_age: int | None = None,
    ) -> str:
        """The URL to send the browser to."""
        metadata = await self._get_metadata()
        query = {
            "client_id": self._config.client_id,
            "response_type": "code",
            "redirect_uri": self._config.redirect_uri,
            # Identity only. Never access to mail, files or anything else the
            # provider would happily hand over.
            "scope": self._config.scope,
            "state": state,
            "nonce": nonce,
            **self._config.authorization_params,
        }
        if self._config.send_pkce:
            query["code_challenge"] = code_challenge
            query["code_challenge_method"] = "S256"
        if ui_locales is not None and "ui_locales" in query:
            query["ui_locales"] = ui_locales
        if max_age is not None:
            query["max_age"] = str(max_age)
        endpoint = str(metadata["authorization_endpoint"])
        sep = "&" if "?" in endpoint else "?"
        return f"{endpoint}{sep}{urlencode(query)}"

    def _client_authentication(self, *, issuer: str) -> dict[str, str]:
        """The client's own credential on the token request.

        The assertion's ``aud`` is the issuer: Idura's guide asks for "your
        Idura Verify domain", which is its issuer, and ID-porten asks for the
        same. A secret goes in the body (``client_secret_post``), which every
        provider here accepts.
        """
        if self._config.signing_key is not None:
            return {
                "client_assertion_type": _CLIENT_ASSERTION_TYPE,
                "client_assertion": client_assertion(
                    self._config.signing_key,
                    client_id=self._config.client_id,
                    audience=issuer,
                ),
            }
        if self._config.client_secret_factory is not None:
            return {"client_secret": self._config.client_secret_factory()}
        # Only reachable with a secret: ProviderConfig refuses none.
        return {"client_secret": str(self._config.client_secret)}

    async def exchange_code(
        self,
        *,
        code: str,
        code_verifier: str,
        nonce: str,
        max_age: int | None = None,
    ) -> OidcProfile:
        """Trade an authorization code for a verified :class:`OidcProfile`."""
        metadata = await self._get_metadata()
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self._config.redirect_uri,
            "client_id": self._config.client_id,
            **self._client_authentication(issuer=str(metadata["issuer"])),
        }
        if self._config.send_pkce:
            form["code_verifier"] = code_verifier
        last_error: httpx.HTTPError | None = None
        response: httpx.Response | None = None
        for attempt in range(1, _TRANSIENT_MAX_ATTEMPTS + 1):
            try:
                async with _http() as http:
                    response = await send_bounded_request(
                        http,
                        "POST",
                        str(metadata["token_endpoint"]),
                        max_bytes=_MAX_RESPONSE_BYTES,
                        max_error_bytes=_MAX_RESPONSE_BYTES,
                        data=form,
                        headers={"Accept": "application/json"},
                    )
                break
            except ResponseTooLargeError as error:
                logger.error(
                    "OIDC provider %s token response exceeded %d bytes (HTTP %d)",
                    self._config.code,
                    error.max_bytes,
                    error.status_code,
                )
                raise OidcError(f"{self._config.code}'s token response was too large") from error
            except (httpx.ConnectTimeout, httpx.ConnectError) as error:
                # TCP never connected, so the single-use authorization code has
                # not reached the provider and one retry on a fresh socket is safe.
                last_error = error
                if attempt < _TRANSIENT_MAX_ATTEMPTS:
                    logger.warning(
                        "OIDC provider %s token endpoint connect failed (%s); retrying once",
                        self._config.code,
                        type(error).__name__,
                    )
                    if _RETRY_BACKOFF_SECONDS > 0:
                        await asyncio.sleep(_RETRY_BACKOFF_SECONDS)
                    continue
                logger.error(
                    "OIDC provider %s token exchange failed: %s",
                    self._config.code,
                    type(error).__name__,
                    exc_info=error,
                )
                raise OidcError(
                    f"could not reach {self._config.code} to redeem the code"
                ) from error
            except httpx.HTTPError as error:
                logger.error(
                    "OIDC provider %s token exchange failed: %s",
                    self._config.code,
                    type(error).__name__,
                    exc_info=error,
                )
                raise OidcError(
                    f"could not reach {self._config.code} to redeem the code"
                ) from error
        if response is None:  # pragma: no cover - loop always sets response or raises
            raise OidcError(
                f"could not reach {self._config.code} to redeem the code"
            ) from last_error
        if response.status_code != httpx.codes.OK:
            # The body carries a machine-readable reason but can echo request
            # parameters; report nothing but the status.
            logger.error(
                "OIDC provider %s rejected authorization code with HTTP %d",
                self._config.code,
                response.status_code,
            )
            raise OidcError(
                f"{self._config.code} rejected the authorization code ({response.status_code})"
            )

        try:
            payload: Any = response.json()
        except ValueError as error:
            logger.error(
                "OIDC provider %s token response was not valid JSON",
                self._config.code,
                exc_info=error,
            )
            raise OidcError(f"{self._config.code}'s token response was not JSON") from error
        if not isinstance(payload, dict):
            logger.error("OIDC provider %s token response was not a JSON object", self._config.code)
            raise OidcError(f"{self._config.code}'s token response was not a JSON object")
        id_token = payload.get("id_token")
        if not isinstance(id_token, str):
            logger.error("OIDC provider %s token response carried no id_token", self._config.code)
            raise OidcError("token response contained no id_token")
        claims = await self._verify_id_token(id_token, nonce=nonce, max_age=max_age)
        return self._config.profile_from(claims)

    async def _verify_id_token(
        self,
        id_token: str,
        *,
        nonce: str,
        max_age: int | None = None,
    ) -> dict[str, Any]:
        try:
            key_id = jwt.get_unverified_header(id_token).get("kid")
        except jwt.PyJWTError as error:
            raise OidcError("id_token is not a well-formed JWT") from error
        if not isinstance(key_id, str) or not key_id.strip():
            raise OidcError("id_token header has no key id")

        signing_key = self._find_key(await self._get_jwks(), key_id)
        if signing_key is None:
            # Key rotation: refetch once before rejecting the token.
            signing_key = self._find_key(await self._get_jwks(refresh=True), key_id)
        if signing_key is None:
            raise OidcError("id_token was signed with an unknown key")

        try:
            claims: dict[str, Any] = jwt.decode(
                id_token,
                # ``.key`` rather than the PyJWK itself: passing the JWK object
                # straight to decode() is only supported in newer PyJWT.
                key=signing_key.key,
                algorithms=["RS256"],
                audience=self._config.client_id,
                # Checked below instead: PyJWT compares the issuer to a single
                # string, and not every provider's is a single string.
                options={
                    "verify_iss": False,
                    "require": ["exp", "iat", "aud", "iss", "sub"],
                },
            )
        except (jwt.PyJWTError, TypeError, ValueError) as error:
            raise OidcError(f"id_token failed verification: {error}") from error

        metadata = await self._get_metadata()
        if not self._config.issuer_matches(str(metadata["issuer"]), claims):
            raise OidcError(f"id_token was not issued by {self._config.code}")
        # OIDC Core §3.1.3.7 rules 4-5: multi-audience tokens require azp == client_id,
        # and whenever azp is present it must match client_id.
        aud = claims.get("aud")
        azp = claims.get("azp")
        if isinstance(aud, list) and len(aud) > 1 and azp != self._config.client_id:
            raise OidcError("id_token azp does not match this client")
        if azp is not None and azp != self._config.client_id:
            raise OidcError("id_token azp does not match this client")
        clean_oidc_subject(claims.get("sub"))
        # The nonce binds this token to the sign-in attempt that started the
        # flow. Without it, a token minted for another session of the same
        # client would be accepted here.
        token_nonce = claims.get("nonce")
        if not isinstance(token_nonce, str) or not hmac.compare_digest(
            token_nonce.encode("utf-8"), nonce.encode("utf-8")
        ):
            raise OidcError("id_token nonce does not match the sign-in attempt")
        if max_age is not None:
            auth_time = claims.get("auth_time")
            if (
                not isinstance(auth_time, (int, float))
                or isinstance(auth_time, bool)
                or not math.isfinite(auth_time)
            ):
                raise OidcError("id_token is missing auth_time for fresh re-authentication")
            age = utc_now().timestamp() - float(auth_time)
            if age > max_age + 300 or age < -300:
                raise OidcError("id_token auth_time is too old for fresh re-authentication")
        return claims

    @staticmethod
    def _find_key(jwks: dict[str, Any], key_id: str) -> jwt.PyJWK | None:
        raw_keys = jwks.get("keys")
        if not isinstance(raw_keys, list):
            raise OidcError("OIDC provider's key set is malformed")
        for raw_key in raw_keys:
            if not isinstance(raw_key, dict):
                continue
            if raw_key.get("kid") != key_id:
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
                raise OidcError("OIDC provider's key set is malformed") from error
        return None

"""ID-porten end-user authentication (OIDC authorization-code flow).

As of 2026 Skatteetaten requires a personal ID-porten login for **validating
and submitting** both the MVA-melding and the skattemelding; Maskinporten is
accepted only for retrieval and information APIs. The submission path is:

1. Send the browser to ID-porten (authorization code + PKCE, scopes such as
   ``openid skatteetaten:mvameldingvalidering altinn:instances.write``; the old
   ``skatteetaten:mvameldinginnsending`` is retired, see docs/integrations/mva.md).
2. Exchange the code here for an ID-porten **access token**.
3. Exchange that for an Altinn token
   (:func:`myntos.integrations.altinn.tokens.exchange_id_porten_token`).
4. Drive the instance API with the Altinn token: validate, submit, feedback.

**This is not a way to sign into Myntos, and it never becomes one.** The
federated login in :mod:`myntos.auth.oidc` answers "who is this user of our
application"; this answers "which person is standing behind this submission to
the state, right now". Sharing an implementation would invite exactly the
conflation the two planes exist to prevent: a Myntos session must never count
as evidence towards Skatteetaten, and an ID-porten login must never create or
attach an account. So the profile handling, the account linking and the
provider registry of that module are all absent here, and what comes back is a
short-lived token rather than an identity.

What *is* shared is the shape of the flow, and the two deliberate differences
from the sign-in client are worth stating:

- **Client authentication is ``private_key_jwt``.** Digdir's default for
  ID-porten integrations, and the only option for a client registered without a
  secret. A ``client_secret`` client is supported too, because some
  registrations have one, but the key is the path this is built around.
- **``acr_values`` is sent, and the returned ``acr`` is checked.** Asking for
  ``idporten-loa-high`` and not verifying what came back would leave the level
  of assurance up to the provider's defaults, and a signature legally attached
  to a personnummer is not the place for that.

The ``pid`` claim (the person's fødselsnummer) is read out of the ID token
because Skatteetaten and Altinn identify the submitter by it. It is returned to
the caller and never stored by this module.

Flow details: docs/integrations/mva.md and docs/integrations/maskinporten.md.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import time
import uuid
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlencode

import httpx
import jwt

from myntos.auth.signing_keys import (
    SigningKey,
    SigningKeyError,
    load_signing_key,
    load_signing_key_material,
)
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.integrations._http_safety import (
    ResponseTooLargeError,
    normalize_discovery_endpoint_url,
    scrub_fnr_text,
    send_bounded_request,
)

logger = logging.getLogger(__name__)

_METADATA_TTL = timedelta(hours=1)
_JWKS_TTL = timedelta(hours=1)
_JWKS_REFRESH_COOLDOWN_SECONDS = 60.0
_HTTP_TIMEOUT = httpx.Timeout(10.0)
_MAX_RESPONSE_BYTES = 1 * 1024 * 1024
_MAX_TOKEN_LIFETIME_SECONDS = 24 * 60 * 60

# The client assertion's lifetime. ID-porten is less strict than Maskinporten
# about the ceiling, but a client-authentication JWT that outlives the request
# it authenticates has no reason to.
_ASSERTION_LIFETIME = timedelta(seconds=60)

_CLIENT_ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"

# ID-porten always needs openid; the interesting scopes are configured, because
# they are ordered from Skatteetaten one at a time and inert until granted.
_BASE_SCOPE = "openid"
DEFAULT_ACR_VALUES = "idporten-loa-high"
_DEFAULT_ACR_VALUES = DEFAULT_ACR_VALUES

IdPortenPurpose = Literal[
    "identitet",
    "bekreft",
    "klienter",
    "mva",
    "skattemelding",
    "aarsregnskap",
]

# Stable presentation order for ``GET /skatt/status`` ``purposes``.
IDPORTEN_PURPOSES: tuple[IdPortenPurpose, ...] = (
    "identitet",
    "bekreft",
    "klienter",
    "mva",
    "skattemelding",
    "aarsregnskap",
)

# Each purpose maps to ``(required_scopes, optional_scopes)``. Asking ID-porten
# only for the scopes the current task needs keeps BankID consent screens clear
# (confirming a company never asks to read or write tax filings) and ensures an
# identity or confirmation login can never be reused to submit to Skatteetaten.
_PURPOSE_SCOPES: dict[IdPortenPurpose, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "identitet": (("openid",), ("profile",)),
    "bekreft": (
        ("openid", "altinn:accessmanagement/authorizedparties"),
        ("profile",),
    ),
    "klienter": (
        ("openid", "altinn:clientdelegations/myclients.read"),
        ("profile", "altinn:accessmanagement/authorizedparties"),
    ),
    "mva": (
        (
            "openid",
            "skatteetaten:mvameldingvalidering",
            "altinn:instances.read",
            "altinn:instances.write",
        ),
        ("profile",),
    ),
    "skattemelding": (
        (
            "openid",
            "skatteetaten:formueinntekt/skattemelding",
            "altinn:instances.read",
            "altinn:instances.write",
        ),
        ("profile",),
    ),
    "aarsregnskap": (
        ("openid", "altinn:instances.read", "altinn:instances.write"),
        ("profile",),
    ),
}


def _client() -> httpx.AsyncClient:
    """The HTTP client one request runs on.

    Its own function so tests have a seam to replace with a stub transport, and
    so the timeout is decided in exactly one place.
    """
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT, trust_env=False, follow_redirects=False)


class IdPortenError(Exception):
    """Any failure in the ID-porten flow."""


class IdPortenNotConfiguredError(IdPortenError):
    """ID-porten was used in a deployment that has not been set up for it."""


class IdPortenScopeNotConfiguredError(IdPortenError):
    """A requested purpose needs an ID-porten scope missing from ``IDPORTEN_SCOPES``.

    Raised before redirecting to Digdir so a missing client registration fails
    fast instead of bouncing the user back from ID-porten with ``invalid_scope``.
    """


class IdPortenAssuranceLevelError(IdPortenError):
    """ID-porten authenticated the user below the required ``acr_values`` floor.

    Raised separately from generic exchange/client failures so callbacks can
    log at ``WARNING`` (never tripping ``/drift/`` server-error alerts) and
    redirect with ``for_lav_sikkerhet`` instead of an opaque error.
    """


@dataclass(frozen=True)
class PkcePair:
    """A PKCE verifier and its S256 challenge (RFC 7636)."""

    verifier: str
    challenge: str


def new_pkce_pair() -> PkcePair:
    """Generate a fresh PKCE verifier/challenge pair."""
    verifier = _b64url(secrets.token_bytes(32))
    return PkcePair(
        verifier=verifier,
        challenge=_b64url(hashlib.sha256(verifier.encode("ascii")).digest()),
    )


@dataclass(frozen=True)
class GovernmentLogin:
    """What an ID-porten login yields: a token, a person, and a deadline.

    Not an account and not a session. The caller uses this to make the calls
    the person just authorized, for as long as ``expires_at`` allows, and then
    it is gone. ``refresh_token`` is carried because ID-porten issues one (90
    days) and a submission flow can outlive a single access token, but nothing
    in this module persists it: where a government token may be stored, and for
    how long, is a decision for the submission code that holds it.
    """

    access_token: str
    expires_at: datetime
    # The person's fødselsnummer, from the ``pid`` claim. Skatteetaten and
    # Altinn identify the submitter by it.
    pid: str
    # Level of assurance actually reached, from the ``acr`` claim.
    acr: str
    subject: str
    refresh_token: str | None
    # The person's name, from Folkeregisteret by way of the ``name`` claim.
    # ``None`` unless the ``profile`` scope was requested *and* granted on this
    # client, which is a per-deployment fact rather than something to assume:
    # scopes are ticked onto a client in Samarbeidsportalen one at a time. Its
    # absence must never fail a login: a submission is attributed to the pid,
    # and the name is only ever used to recognise the same person in
    # Enhetsregisteret.
    name: str | None = None
    # Space-separated scopes returned by ID-porten's token response, if sent.
    # Recorded on ``GovernmentLoginAttempt.granted_scope`` so downstream routes
    # only accept tokens that actually hold the scopes their purpose requires.
    scope: str | None = None

    def is_usable(self, *, at: datetime | None = None) -> bool:
        return (at or utc_now()) < self.expires_at


class IdPortenClient:
    """Talks to one ID-porten integration. Caches discovery and signing keys."""

    def __init__(
        self,
        *,
        client_id: str,
        redirect_uri: str,
        well_known_url: str,
        scope: str,
        acr_values: str,
        signing_key: SigningKey | None = None,
        client_secret: str | None = None,
    ) -> None:
        if signing_key is None and client_secret is None:
            raise IdPortenNotConfiguredError(
                "an ID-porten client authenticates with either a private key or "
                "a client secret; neither is configured"
            )
        self._client_id = client_id
        self._redirect_uri = redirect_uri
        self._well_known_url = well_known_url
        self._scope = scope
        self._acr_values = acr_values.strip() or _DEFAULT_ACR_VALUES
        self._signing_key = signing_key
        self._client_secret = client_secret
        self._metadata: dict[str, Any] | None = None
        self._metadata_fetched_at = utc_now() - _METADATA_TTL
        self._jwks: dict[str, Any] | None = None
        self._jwks_fetched_at = utc_now() - _JWKS_TTL
        self._last_forced_jwks_refresh: float | None = None

    @property
    def scope(self) -> str:
        return self._scope

    @property
    def redirect_uri(self) -> str:
        return self._redirect_uri

    async def issuer(self) -> str:
        """The issuer from the discovery document.

        Exposed because whether this client points at a test environment is a
        question worth being able to ask of the *provider* rather than of our own
        configuration (see :mod:`myntos.auth.idporten.testid`).
        """
        metadata = await self._get_metadata()
        return str(metadata["issuer"])

    async def authorization_url(
        self,
        *,
        state: str,
        nonce: str,
        code_challenge: str,
        login_hint: str | None = None,
        ui_locales: str = "nb",
        scope: str | None = None,
    ) -> str:
        """The URL to send the browser to.

        ``state``, ``nonce`` and the PKCE challenge all have to survive the
        redirect and come back matched; storing them is the caller's job, the
        same way it is for the sign-in flow.

        ``login_hint`` is only for TestID's automated login in the test
        environment (:mod:`myntos.auth.idporten.testid`), which is also where the
        guards against using it anywhere else live. A real login never sets it:
        which person is signing in is theirs to decide, not ours to hint at.

        ``scope`` narrows the authorization request to a single purpose's scopes
        (see :func:`resolve_scope_for_purpose`); omitted, falls back to the
        client's full configured scope string.
        """
        metadata = await self._get_metadata()
        query = {
            "client_id": self._client_id,
            "response_type": "code",
            "redirect_uri": self._redirect_uri,
            "scope": scope if scope is not None else self._scope,
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            # The level of assurance this login must reach. Checked again on the
            # way back: asking is not the same as getting.
            "acr_values": self._acr_values,
            # Norwegian by default; switches to "en" when the user explicitly chose
            # English in Myntos so a stray browser Accept-Language never overrides
            # Norwegian tax filers while English users get an English consent screen.
            "ui_locales": "en" if ui_locales == "en" else "nb",
        }
        if login_hint is not None:
            query["login_hint"] = login_hint
        endpoint = str(metadata["authorization_endpoint"])
        sep = "&" if "?" in endpoint else "?"
        return f"{endpoint}{sep}{urlencode(query)}"

    async def exchange_code(self, *, code: str, code_verifier: str, nonce: str) -> GovernmentLogin:
        """Trade an authorization code for a verified :class:`GovernmentLogin`."""
        metadata = await self._get_metadata()
        form: dict[str, str] = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self._redirect_uri,
            "client_id": self._client_id,
            "code_verifier": code_verifier,
        }
        form.update(self._client_authentication(issuer=str(metadata["issuer"])))

        async with _client() as http:
            try:
                response = await send_bounded_request(
                    http,
                    "POST",
                    str(metadata["token_endpoint"]),
                    max_bytes=_MAX_RESPONSE_BYTES,
                    max_error_bytes=_MAX_RESPONSE_BYTES,
                    data=form,
                    headers={"Accept": "application/json"},
                )
            except ResponseTooLargeError as error:
                logger.error(
                    "ID-porten token exchange response exceeded %d bytes (HTTP %d)",
                    error.max_bytes,
                    error.status_code,
                )
                raise IdPortenError("ID-porten's token response was too large") from error
            except httpx.HTTPError as error:
                logger.error(
                    "ID-porten token exchange failed: %s", type(error).__name__, exc_info=error
                )
                raise IdPortenError("could not reach ID-porten") from error

        if response.status_code != httpx.codes.OK:
            logger.error("ID-porten token exchange answered HTTP %d", response.status_code)
            raise IdPortenError(
                f"ID-porten rejected the authorization code ({response.status_code})"
                + _token_error(response)
            )

        try:
            payload: Any = response.json()
        except ValueError as error:
            logger.error("ID-porten token response was not valid JSON", exc_info=error)
            raise IdPortenError("ID-porten's token response was not JSON") from error

        if not isinstance(payload, dict):
            logger.error("ID-porten token response was not a JSON object")
            raise IdPortenError("ID-porten's token response was not a JSON object")

        access_token = payload.get("access_token")
        id_token = payload.get("id_token")
        if not isinstance(access_token, str) or not access_token:
            logger.error("ID-porten token response carried no access_token")
            raise IdPortenError("ID-porten's token response carried no access_token")
        if not isinstance(id_token, str):
            logger.error("ID-porten token response carried no id_token")
            raise IdPortenError("ID-porten's token response carried no id_token")

        claims = await self._verify_id_token(id_token, nonce=nonce)
        refresh_token = payload.get("refresh_token")
        lifetime = _bounded_lifetime(payload.get("expires_in", 0))

        raw_scope = payload.get("scope")
        granted_scope = (
            raw_scope.strip() if isinstance(raw_scope, str) and raw_scope.strip() else None
        )

        return GovernmentLogin(
            access_token=access_token,
            expires_at=utc_now() + lifetime,
            pid=_pid_from(claims),
            acr=str(claims.get("acr", "")),
            subject=str(claims["sub"]).strip(),
            refresh_token=refresh_token if isinstance(refresh_token, str) else None,
            name=_name_from(claims),
            scope=granted_scope,
        )

    def _client_authentication(self, *, issuer: str) -> dict[str, str]:
        """The client's own credentials on the token request.

        ``private_key_jwt`` when a key is configured: ``aud`` is the issuer,
        which is what Digdir expects, and ``iss``/``sub`` are both the client id
        as RFC 7523 §2.2 requires for client authentication.
        """
        if self._signing_key is not None:
            issued_at = utc_now()
            assertion = jwt.encode(
                {
                    "iss": self._client_id,
                    "sub": self._client_id,
                    "aud": issuer,
                    "iat": int(issued_at.timestamp()),
                    "exp": int((issued_at + _ASSERTION_LIFETIME).timestamp()),
                    "jti": str(uuid.uuid4()),
                },
                self._signing_key.key,
                algorithm=self._signing_key.algorithm,
                headers={"kid": self._signing_key.kid},
            )
            return {
                "client_assertion_type": _CLIENT_ASSERTION_TYPE,
                "client_assertion": assertion,
            }
        # Only reachable when a secret was configured: the constructor refuses a
        # client with neither.
        return {"client_secret": str(self._client_secret)}

    async def _verify_id_token(self, id_token: str, *, nonce: str) -> dict[str, Any]:
        """Verify signature, issuer, audience, nonce and level of assurance."""
        try:
            key_id = jwt.get_unverified_header(id_token).get("kid")
        except jwt.PyJWTError as error:
            raise IdPortenError("id_token is not a well-formed JWT") from error
        if not isinstance(key_id, str) or not key_id.strip():
            raise IdPortenError("id_token header has no key id")

        signing_key = self._find_key(await self._get_jwks(), key_id)
        if signing_key is None:
            # Key rotation: refetch once before rejecting the token.
            signing_key = self._find_key(await self._get_jwks(refresh=True), key_id)
        if signing_key is None:
            raise IdPortenError("id_token was signed with an unknown key")

        metadata = await self._get_metadata()
        try:
            claims: dict[str, Any] = jwt.decode(
                id_token,
                key=signing_key.key,
                algorithms=["RS256"],
                audience=self._client_id,
                issuer=str(metadata["issuer"]),
                options={"require": ["exp", "iat", "aud", "iss", "sub"]},
            )
        except (jwt.PyJWTError, TypeError, ValueError) as error:
            raise IdPortenError(f"id_token failed verification: {error}") from error

        aud = claims.get("aud")
        azp = claims.get("azp")
        if isinstance(aud, list) and len(aud) > 1 and azp != self._client_id:
            raise IdPortenError("id_token azp does not match this client")
        if azp is not None and azp != self._client_id:
            raise IdPortenError("id_token azp does not match this client")

        token_sub = claims.get("sub")
        if not isinstance(token_sub, str) or not token_sub.strip():
            raise IdPortenError("id_token carries no usable 'sub' claim")

        token_nonce = claims.get("nonce")
        if not isinstance(token_nonce, str) or not hmac.compare_digest(
            token_nonce.encode("utf-8"), nonce.encode("utf-8")
        ):
            raise IdPortenError("id_token nonce does not match the login attempt")
        # The requested level of assurance is a requirement, not a preference.
        # Accepting a lower one would mean a MinID login signing a tax return.
        if claims.get("acr") != self._acr_values:
            raise IdPortenAssuranceLevelError(
                f"ID-porten authenticated at '{claims.get('acr')}', "
                f"but '{self._acr_values}' was required"
            )
        return claims

    async def _get_metadata(self) -> dict[str, Any]:
        if self._metadata is not None and utc_now() - self._metadata_fetched_at < _METADATA_TTL:
            return self._metadata
        async with _client() as http:
            try:
                response = await send_bounded_request(
                    http,
                    "GET",
                    self._well_known_url,
                    max_bytes=_MAX_RESPONSE_BYTES,
                    max_error_bytes=_MAX_RESPONSE_BYTES,
                )
            except ResponseTooLargeError as error:
                logger.error(
                    "ID-porten discovery document exceeded %d bytes (HTTP %d)",
                    error.max_bytes,
                    error.status_code,
                )
                raise IdPortenError("ID-porten's discovery document was too large") from error
            except httpx.HTTPError as error:
                logger.error(
                    "ID-porten discovery fetch failed: %s", type(error).__name__, exc_info=error
                )
                raise IdPortenError("could not read ID-porten's discovery document") from error
        if response.status_code != httpx.codes.OK:
            logger.error("ID-porten discovery answered HTTP %d", response.status_code)
            raise IdPortenError(
                f"could not read ID-porten's discovery document ({response.status_code})"
            )
        try:
            metadata: Any = response.json()
        except ValueError as error:
            logger.error("ID-porten discovery document was not valid JSON", exc_info=error)
            raise IdPortenError("ID-porten's discovery document was not JSON") from error
        if not isinstance(metadata, dict):
            logger.error("ID-porten discovery document was not a JSON object")
            raise IdPortenError("ID-porten's discovery document was not a JSON object")
        for required in ("authorization_endpoint", "token_endpoint", "jwks_uri", "issuer"):
            value = metadata.get(required)
            if not isinstance(value, str) or not value.strip():
                logger.error("ID-porten discovery document missing required field %s", required)
                raise IdPortenError(f"discovery document is missing '{required}'")
        normalized_metadata = dict(metadata)
        for endpoint_field in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            normalized_url = normalize_discovery_endpoint_url(
                metadata[endpoint_field], well_known_url=self._well_known_url
            )
            if normalized_url is None:
                logger.error("ID-porten discovery document has invalid URL for %s", endpoint_field)
                raise IdPortenError(f"discovery document has invalid '{endpoint_field}'")
            normalized_metadata[endpoint_field] = normalized_url
        self._metadata = normalized_metadata
        self._metadata_fetched_at = utc_now()
        return normalized_metadata

    async def _get_jwks(self, *, refresh: bool = False) -> dict[str, Any]:
        if self._jwks is not None and not refresh and utc_now() - self._jwks_fetched_at < _JWKS_TTL:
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
        async with _client() as http:
            try:
                response = await send_bounded_request(
                    http,
                    "GET",
                    str(metadata["jwks_uri"]),
                    max_bytes=_MAX_RESPONSE_BYTES,
                    max_error_bytes=_MAX_RESPONSE_BYTES,
                )
            except ResponseTooLargeError as error:
                logger.error(
                    "ID-porten JWKS response exceeded %d bytes (HTTP %d)",
                    error.max_bytes,
                    error.status_code,
                )
                raise IdPortenError("ID-porten's key set was too large") from error
            except httpx.HTTPError as error:
                logger.error(
                    "ID-porten JWKS fetch failed: %s", type(error).__name__, exc_info=error
                )
                raise IdPortenError("could not read ID-porten's key set") from error
        if response.status_code != httpx.codes.OK:
            logger.error("ID-porten JWKS answered HTTP %d", response.status_code)
            raise IdPortenError(f"could not read ID-porten's key set ({response.status_code})")
        try:
            jwks: Any = response.json()
        except ValueError as error:
            logger.error("ID-porten JWKS was not valid JSON", exc_info=error)
            raise IdPortenError("ID-porten's key set was not JSON") from error
        if not isinstance(jwks, dict) or not isinstance(jwks.get("keys"), list):
            logger.error("ID-porten JWKS had an unexpected JSON shape")
            raise IdPortenError("ID-porten's key set is malformed")
        self._jwks = jwks
        self._jwks_fetched_at = utc_now()
        return jwks

    @staticmethod
    def _find_key(jwks: dict[str, Any], key_id: str) -> jwt.PyJWK | None:
        raw_keys = jwks.get("keys")
        if not isinstance(raw_keys, list):
            raise IdPortenError("ID-porten's key set is malformed")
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
                raise IdPortenError("ID-porten's key set is malformed") from error
        return None


def _bounded_lifetime(raw: Any) -> timedelta:
    """Convert ``expires_in`` to a clamped non-negative ``timedelta`` without overflow."""
    if isinstance(raw, bool):
        return timedelta(0)
    try:
        seconds = int(raw)
    except (TypeError, ValueError, OverflowError):
        return timedelta(0)
    clamped = max(0, min(seconds, _MAX_TOKEN_LIFETIME_SECONDS))
    return timedelta(seconds=clamped)


# RFC 6749 § 5.2's error codes, the only values of ``error`` repeated from a
# refused token request. The body used to be dropped entirely because it can
# echo request parameters, and that left every refusal reading "401": a ``kid``
# the portal does not know, a key never registered and a spent code all looked
# the same (found 2026-10-09, on the TT02 client, where ID-porten's own words
# were "Key identifier (kid) reference not found"). ``error`` is reported only
# when it is one of these, and ``error_description`` is Digdir's prose about
# the client's own request, cut short.
_TOKEN_ERRORS = frozenset(
    {
        "invalid_request",
        "invalid_client",
        "invalid_grant",
        "unauthorized_client",
        "unsupported_grant_type",
        "invalid_scope",
    }
)


def _token_error(response: httpx.Response) -> str:
    """``: <error> <description>`` from a refused token request, or nothing."""
    try:
        body = response.json()
    except ValueError:
        return ""
    if not isinstance(body, dict) or body.get("error") not in _TOKEN_ERRORS:
        return ""
    description = body.get("error_description")
    detail = f": {body['error']}"
    if isinstance(description, str) and description.strip():
        detail += f" - {scrub_fnr_text(description.strip(), limit=200)}"
    return detail


def _pid_from(claims: dict[str, Any]) -> str:
    """The submitter's fødselsnummer.

    ID-porten puts it in ``pid``. Without it there is nobody to attribute a
    submission to, so its absence is a failure rather than a missing field:
    Altinn and Skatteetaten both key the instance owner on this number.
    """
    pid = claims.get("pid")
    if not isinstance(pid, str) or not pid.strip():
        raise IdPortenError("id_token carries no 'pid', so the login identifies no person")
    return pid.strip()


def _name_from(claims: dict[str, Any]) -> str | None:
    """The person's name, if this login carried one.

    Unlike :func:`_pid_from`, an absence is not a failure. The ``name`` claim
    comes with the ``profile`` scope, which is granted per client, so a
    deployment that has not been given it gets a perfectly usable login with no
    name on it.
    """
    name = claims.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    return name.strip()


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def configured_scope(settings: Settings | None = None) -> str:
    """The scope string this deployment asks ID-porten for.

    ``openid`` always, plus whatever Skatteetaten has granted. Duplicates are
    removed and the order preserved, so a configured value that repeats
    ``openid`` is not sent twice.
    """
    settings = settings or get_settings()
    scopes = [_BASE_SCOPE, *settings.idporten_scopes.split()]
    return " ".join(dict.fromkeys(scopes))


def required_scopes_for(purpose: IdPortenPurpose) -> frozenset[str]:
    """The scopes an ID-porten token must carry to satisfy ``purpose``."""
    return frozenset(_PURPOSE_SCOPES[purpose][0])


def resolve_scope_for_purpose(
    purpose: IdPortenPurpose | None,
    settings: Settings | None = None,
) -> str:
    """Resolve the minimal ID-porten ``scope`` string for ``purpose``.

    When ``purpose`` is ``None`` (legacy callers and older mobile binaries),
    returns :func:`configured_scope` unchanged. When ``purpose`` is specified
    and ``IDPORTEN_SCOPES`` is configured, refuses early with
    :class:`IdPortenScopeNotConfiguredError` if any required scope other than
    ``openid`` is missing from the deployment's configuration, and includes
    optional scopes (such as ``profile``) only when configured.
    """
    settings = settings or get_settings()
    if purpose is None:
        return configured_scope(settings)
    required, optional = _PURPOSE_SCOPES[purpose]
    configured = set(settings.idporten_scopes.split())
    if configured:
        missing = [scope for scope in required if scope != _BASE_SCOPE and scope not in configured]
        if missing:
            raise IdPortenScopeNotConfiguredError(
                f"ID-porten scope(s) not configured for purpose '{purpose}': {', '.join(missing)}"
            )
    scopes = [_BASE_SCOPE, *required, *(opt for opt in optional if opt in configured)]
    return " ".join(dict.fromkeys(scopes))


def satisfied_purposes(
    granted_scopes: AbstractSet[str] | None,
    *,
    configured_scopes: AbstractSet[str] | None = None,
) -> list[str]:
    """Ordered list of purposes satisfied by a token's ``granted_scopes``.

    Legacy rows recorded before purpose-scoped logins have
    ``granted_scopes=None``; they were issued with the deployment's full
    configured scope set, so they satisfy every purpose whose required scopes
    are in ``configured_scopes`` (or every purpose when ``configured_scopes``
    is empty, such as minimal unit-test fixtures).
    """
    if granted_scopes is None:
        if configured_scopes:
            effective = set(configured_scopes) | {_BASE_SCOPE}
            return [p for p in IDPORTEN_PURPOSES if required_scopes_for(p) <= effective]
        return list(IDPORTEN_PURPOSES)
    return [p for p in IDPORTEN_PURPOSES if required_scopes_for(p) <= granted_scopes]


# One client per process: it caches the discovery document and the key set, and
# discarding that per login would add two round trips to every one.
_CLIENT: IdPortenClient | None = None


def reset_client() -> None:
    """Drop the cached client. For tests that change the configuration."""
    global _CLIENT
    _CLIENT = None


def is_configured(settings: Settings | None = None) -> bool:
    """Whether this deployment can start an ID-porten login at all.

    The submission features are offered on the strength of this, the same way
    the sign-in buttons are: a half-configured integration should be absent
    rather than a button that fails on click.
    """
    settings = settings or get_settings()
    # A blank value counts as unset. ``.env.example`` ships every one of these
    # empty, so reading "the variable exists" as "the credential is there" would
    # offer a submission flow that fails at the first token request.
    return bool(
        (settings.idporten_client_id or "").strip()
        and (settings.idporten_redirect_uri or "").strip()
        and (
            settings.idporten_key_file is not None
            or settings.idporten_key_material is not None
            or _secret(settings)
        )
    )


def _secret(settings: Settings) -> str | None:
    """The configured client secret, or ``None`` when it is blank or absent."""
    secret = settings.idporten_client_secret
    if secret is None:
        return None
    return secret.get_secret_value().strip() or None


def build_client(settings: Settings) -> IdPortenClient:
    """The configured ID-porten client, or raise a readable error."""
    client_id = (settings.idporten_client_id or "").strip()
    redirect_uri = (settings.idporten_redirect_uri or "").strip()
    if not client_id or not redirect_uri:
        raise IdPortenNotConfiguredError(
            "ID-porten is not configured. Set IDPORTEN_CLIENT_ID and "
            "IDPORTEN_REDIRECT_URI (registered identically in "
            "Samarbeidsportalen). See docs/integrations/mva.md."
        )

    signing_key: SigningKey | None = None
    material = settings.idporten_key_material
    key_path = settings.idporten_key_file
    try:
        if material is not None:
            signing_key = load_signing_key_material(
                material, kid=settings.idporten_kid, source="IDPORTEN_JWK"
            )
        elif key_path is not None:
            signing_key = load_signing_key(key_path, kid=settings.idporten_kid)
    except SigningKeyError as error:
        raise IdPortenError(f"the ID-porten client key is unusable: {error}") from error

    client_secret = _secret(settings)
    if signing_key is None and not client_secret:
        raise IdPortenNotConfiguredError(
            "ID-porten needs a client credential: set IDPORTEN_JWK_PATH (with "
            "IDPORTEN_KID for a PEM) for private_key_jwt, or "
            "IDPORTEN_CLIENT_SECRET for a secret-based client."
        )

    return IdPortenClient(
        client_id=client_id,
        redirect_uri=redirect_uri,
        well_known_url=settings.idporten_well_known_url,
        scope=configured_scope(settings),
        acr_values=settings.idporten_acr_values.strip() or _DEFAULT_ACR_VALUES,
        signing_key=signing_key,
        client_secret=client_secret or None,
    )


def get_client() -> IdPortenClient:
    """The process-wide ID-porten client."""
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = build_client(get_settings())
    return _CLIENT

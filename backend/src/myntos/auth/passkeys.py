"""Pure-Python WebAuthn (FIDO2 Passkeys) verification and company 2FA policy.

Implements a minimal RFC 8949 CBOR decoder, RFC 8152 COSE_Key decoder
(``-7`` ES256 / NIST P-256 and ``-257`` RS256), WebAuthn ``authenticatorData``
and ``clientDataJSON`` checks, signature verification via ``cryptography``,
single-use challenge consumption, and per-company mandatory 2FA compliance
evaluation, with ZERO extra pip dependencies.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import secrets
import struct
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final
from urllib.parse import urlparse

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from sqlalchemy import delete, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.biometric import p1363_ecdsa_to_der
from myntos.auth.company_2fa import (
    CompanyTwoFactorSummary as CompanyTwoFactorSummary,
)
from myntos.auth.company_2fa import assert_company_2fa_satisfied as assert_company_2fa_satisfied
from myntos.auth.company_2fa import (
    evaluate_company_2fa_compliance as evaluate_company_2fa_compliance,
)
from myntos.auth.company_2fa import get_company_security_policy as get_company_security_policy
from myntos.auth.company_2fa import (
    summarize_company_2fa_compliance as summarize_company_2fa_compliance,
)
from myntos.auth.company_2fa import upsert_company_security_policy as upsert_company_security_policy
from myntos.auth.passkey_models import (
    PasskeyChallenge,
    PasskeyCredential,
)
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import Settings, get_settings
from myntos.core.security import is_insecure_production_origin
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.errors import (
    AccountDisabledError,
    BankidAccountError,
)
from myntos.domain.identity.models import User, UserSession, UserTotp

COSE_ALG_ES256: Final[int] = -7
COSE_ALG_RS256: Final[int] = -257
SUPPORTED_COSE_ALGORITHMS: Final[frozenset[int]] = frozenset({COSE_ALG_ES256, COSE_ALG_RS256})

CHALLENGE_LIFETIME: Final[timedelta] = timedelta(minutes=5)
MAX_PASSKEYS_PER_USER: Final[int] = 15
_MAX_CBOR_DEPTH: Final[int] = 32
_MAX_PAYLOAD_BYTES: Final[int] = 64 * 1024
# PasskeyCredential.sign_count is a signed 32-bit PostgreSQL INTEGER (int4).
_MAX_SIGN_COUNT: Final[int] = (1 << 31) - 1
_FLAG_USER_PRESENT: Final[int] = 0x01
_FLAG_USER_VERIFIED: Final[int] = 0x04
_FLAG_ATTESTED_CREDENTIAL_DATA: Final[int] = 0x40


# --- Domain errors ------------------------------------------------------------


class PasskeyError(Exception):
    """Base error for WebAuthn passkey operations."""


class PasskeyNotFoundError(PasskeyError):
    """No active passkey with that id exists on the caller's account."""


class PasskeyChallengeError(PasskeyError):
    """The WebAuthn challenge is unknown, expired, or already used."""


class InvalidPasskeyPayloadError(PasskeyError):
    """The submitted WebAuthn registration or assertion payload is malformed or invalid."""


class PasskeyVerificationError(PasskeyError):
    """The WebAuthn signature, origin, RP ID, or sign counter failed verification."""


class PasskeyLimitError(PasskeyError):
    """The account already has the maximum number of active passkeys."""


class DuplicatePasskeyError(PasskeyError):
    """This passkey credential is already registered."""


# --- Base64url helpers --------------------------------------------------------


def b64url_encode(data: bytes) -> str:
    """Return unpadded RFC 4648 base64url ASCII string."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(value: str, *, max_bytes: int = _MAX_PAYLOAD_BYTES) -> bytes:
    """Strictly decode base64url (or standard base64) with optional omitted padding."""
    cleaned = value.strip()
    if not cleaned:
        raise InvalidPasskeyPayloadError("tom base64url-verdi i WebAuthn-svar")
    if len(cleaned) > max_bytes * 2:
        raise InvalidPasskeyPayloadError("WebAuthn-data overstiger tillatt størrelse")
    normalised = cleaned.replace("-", "+").replace("_", "/")
    pad = (-len(normalised)) % 4
    try:
        decoded = base64.b64decode(normalised + ("=" * pad), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise InvalidPasskeyPayloadError("ugyldig base64url-koding i WebAuthn-svar") from exc
    if len(decoded) > max_bytes:
        raise InvalidPasskeyPayloadError("WebAuthn-data overstiger tillatt størrelse")
    return decoded


# --- Minimal RFC 8949 CBOR decoder --------------------------------------------


def _read_cbor_uint(buf: bytes, offset: int, addl: int) -> tuple[int, int]:
    if addl < 24:
        return addl, offset
    if addl == 24:
        if offset + 1 > len(buf):
            raise InvalidPasskeyPayloadError("avkortet CBOR-heltall (1 byte)")
        return buf[offset], offset + 1
    if addl == 25:
        if offset + 2 > len(buf):
            raise InvalidPasskeyPayloadError("avkortet CBOR-heltall (2 byte)")
        return int.from_bytes(buf[offset : offset + 2], "big"), offset + 2
    if addl == 26:
        if offset + 4 > len(buf):
            raise InvalidPasskeyPayloadError("avkortet CBOR-heltall (4 byte)")
        return int.from_bytes(buf[offset : offset + 4], "big"), offset + 4
    if addl == 27:
        if offset + 8 > len(buf):
            raise InvalidPasskeyPayloadError("avkortet CBOR-heltall (8 byte)")
        return int.from_bytes(buf[offset : offset + 8], "big"), offset + 8
    raise InvalidPasskeyPayloadError("ustøttet CBOR-lengdekode")


def decode_cbor(buf: bytes, offset: int = 0, depth: int = 0) -> tuple[Any, int]:
    """Decode one definite-length CBOR item from ``buf`` starting at ``offset``.

    Returns ``(value, next_offset)``. Raises :class:`InvalidPasskeyPayloadError`
    on malformed or truncated input.
    """
    if depth > _MAX_CBOR_DEPTH:
        raise InvalidPasskeyPayloadError("CBOR-strukturen er for dypt nøstet")
    if offset >= len(buf):
        raise InvalidPasskeyPayloadError("uventet slutt på CBOR-data")

    initial = buf[offset]
    offset += 1
    major = initial >> 5
    addl = initial & 0x1F

    if major == 0:  # unsigned integer
        return _read_cbor_uint(buf, offset, addl)
    if major == 1:  # negative integer
        val, offset = _read_cbor_uint(buf, offset, addl)
        return -1 - val, offset
    if major == 2:  # byte string
        length, offset = _read_cbor_uint(buf, offset, addl)
        if offset + length > len(buf):
            raise InvalidPasskeyPayloadError("avkortet CBOR-bytestreng")
        return buf[offset : offset + length], offset + length
    if major == 3:  # UTF-8 text string
        length, offset = _read_cbor_uint(buf, offset, addl)
        if offset + length > len(buf):
            raise InvalidPasskeyPayloadError("avkortet CBOR-tekststreng")
        try:
            text = buf[offset : offset + length].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise InvalidPasskeyPayloadError("ugyldig UTF-8 i CBOR-tekststreng") from exc
        return text, offset + length
    if major == 4:  # array
        count, offset = _read_cbor_uint(buf, offset, addl)
        if count > 4096:
            raise InvalidPasskeyPayloadError("CBOR-liste overstiger tillatt lengde")
        items: list[Any] = []
        for _ in range(count):
            item, offset = decode_cbor(buf, offset, depth + 1)
            items.append(item)
        return items, offset
    if major == 5:  # map
        count, offset = _read_cbor_uint(buf, offset, addl)
        if count > 4096:
            raise InvalidPasskeyPayloadError("CBOR-kart overstiger tillatt lengde")
        mapping: dict[Any, Any] = {}
        for _ in range(count):
            key, offset = decode_cbor(buf, offset, depth + 1)
            val, offset = decode_cbor(buf, offset, depth + 1)
            if isinstance(key, bool) or not isinstance(key, (int, str, bytes)):
                raise InvalidPasskeyPayloadError("ugyldig nøkkeltype i CBOR-kart")
            if key in mapping:
                raise InvalidPasskeyPayloadError("duplisert nøkkel i CBOR-kart")
            mapping[key] = val
        return mapping, offset
    if major == 6:  # semantic tag
        _, offset = _read_cbor_uint(buf, offset, addl)
        return decode_cbor(buf, offset, depth + 1)
    if major == 7:  # simple values and floats
        if addl == 20:
            return False, offset
        if addl == 21:
            return True, offset
        if addl in {22, 23}:
            return None, offset
        if addl == 24:
            if offset + 1 > len(buf):
                raise InvalidPasskeyPayloadError("avkortet CBOR-enkelverdi")
            return buf[offset], offset + 1
        if addl == 25:
            if offset + 2 > len(buf):
                raise InvalidPasskeyPayloadError("avkortet CBOR float16")
            return struct.unpack(">e", buf[offset : offset + 2])[0], offset + 2
        if addl == 26:
            if offset + 4 > len(buf):
                raise InvalidPasskeyPayloadError("avkortet CBOR float32")
            return struct.unpack(">f", buf[offset : offset + 4])[0], offset + 4
        if addl == 27:
            if offset + 8 > len(buf):
                raise InvalidPasskeyPayloadError("avkortet CBOR float64")
            return struct.unpack(">d", buf[offset : offset + 8])[0], offset + 8
    raise InvalidPasskeyPayloadError("ustøttet CBOR-type")


# --- COSE public key & WebAuthn authenticatorData -----------------------------


def cose_key_to_public_key_pem(cose_map: dict[Any, Any]) -> tuple[str, int]:
    """Convert a decoded COSE_Key map to ``(public_key_pem, cose_algorithm)``.

    Supports ES256 (``alg = -7``, NIST P-256) and RS256 (``alg = -257``, RSA
    with >= 2048-bit modulus).
    """
    alg = cose_map.get(3)
    kty = cose_map.get(1)
    if isinstance(alg, bool) or not isinstance(alg, int) or alg not in SUPPORTED_COSE_ALGORITHMS:
        raise InvalidPasskeyPayloadError(
            "passnøkkel-algoritmen støttes ikke (støtter ES256/-7 og RS256/-257)"
        )

    if alg == COSE_ALG_ES256:
        crv = cose_map.get(-1)
        x_raw = cose_map.get(-2)
        y_raw = cose_map.get(-3)
        if isinstance(kty, bool) or isinstance(crv, bool) or kty != 2 or crv != 1:
            raise InvalidPasskeyPayloadError("ugyldig COSE EC2/P-256-nøkkel")
        if not isinstance(x_raw, bytes) or not isinstance(y_raw, bytes):
            raise InvalidPasskeyPayloadError("mangler x/y-koordinater i COSE EC2-nøkkel")
        if len(x_raw) != 32 or len(y_raw) != 32:
            raise InvalidPasskeyPayloadError("ugyldig koordinatlengde for P-256-nøkkel")
        try:
            pub_ec = ec.EllipticCurvePublicNumbers(
                int.from_bytes(x_raw, "big"),
                int.from_bytes(y_raw, "big"),
                ec.SECP256R1(),
            ).public_key()
        except ValueError as exc:
            raise InvalidPasskeyPayloadError("punktet ligger ikke på P-256-kurven") from exc
        pem = pub_ec.public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode("ascii")
        return pem, COSE_ALG_ES256

    # RS256 (-257)
    n_raw = cose_map.get(-1)
    e_raw = cose_map.get(-2)
    if (
        isinstance(kty, bool)
        or kty != 3
        or not isinstance(n_raw, bytes)
        or not isinstance(e_raw, bytes)
    ):
        raise InvalidPasskeyPayloadError("ugyldig COSE RSA-nøkkel")
    if len(e_raw) < 1 or len(e_raw) > 33 or len(n_raw) > 1025:
        raise InvalidPasskeyPayloadError("ugyldige RSA-parametere")
    n_int = int.from_bytes(n_raw, "big")
    e_int = int.from_bytes(e_raw, "big")
    if not (2048 <= n_int.bit_length() <= 8192):
        raise InvalidPasskeyPayloadError("RSA-nøkkel må være mellom 2048 og 8192 bit")
    # Cap RSA public exponent at 256 bits (NIST SP 800-56B / FIPS 186-4) so
    # crafted huge exponents cannot amplify signature-verification CPU cost.
    if e_int < 3 or e_int % 2 == 0 or e_int.bit_length() > 256 or e_int >= n_int:
        raise InvalidPasskeyPayloadError("ugyldig RSA-eksponent")
    try:
        pub_rsa = rsa.RSAPublicNumbers(e_int, n_int).public_key()
    except ValueError as exc:
        raise InvalidPasskeyPayloadError("ugyldige RSA-parametere") from exc
    pem = pub_rsa.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    return pem, COSE_ALG_RS256


@dataclass(frozen=True)
class ParsedAuthData:
    """Decoded fields of WebAuthn ``authenticatorData``."""

    rp_id_hash: bytes
    flags: int
    sign_count: int
    credential_id: bytes | None = None
    public_key_pem: str | None = None
    algorithm: int | None = None

    @property
    def user_present(self) -> bool:
        return bool(self.flags & _FLAG_USER_PRESENT)

    @property
    def user_verified(self) -> bool:
        return bool(self.flags & _FLAG_USER_VERIFIED)


def parse_auth_data(auth_data: bytes, *, expect_attested_credential: bool) -> ParsedAuthData:
    """Parse binary WebAuthn ``authenticatorData`` and optional attested COSE key."""
    if len(auth_data) < 37:
        raise InvalidPasskeyPayloadError("authenticatorData er kortere enn 37 byte")
    rp_id_hash = auth_data[0:32]
    flags = auth_data[32]
    sign_count = int.from_bytes(auth_data[33:37], "big")
    if sign_count > _MAX_SIGN_COUNT:
        raise InvalidPasskeyPayloadError("ugyldig signaturteller i authenticatorData")

    if not expect_attested_credential:
        return ParsedAuthData(rp_id_hash=rp_id_hash, flags=flags, sign_count=sign_count)

    if not (flags & _FLAG_ATTESTED_CREDENTIAL_DATA):
        raise InvalidPasskeyPayloadError(
            "authenticatorData mangler registrert nøkkeldata (AT-flagg)"
        )
    if len(auth_data) < 55:
        raise InvalidPasskeyPayloadError("avkortet attestedCredentialData i authenticatorData")
    # bytes 37..53 = 16-byte AAGUID
    cred_id_len = int.from_bytes(auth_data[53:55], "big")
    # PasskeyCredential.credential_id is String(512) (unpadded base64url), which
    # holds at most 384 raw bytes; reject larger IDs cleanly before hitting DB.
    if cred_id_len == 0 or cred_id_len > 384 or 55 + cred_id_len >= len(auth_data):
        raise InvalidPasskeyPayloadError("ugyldig lengde på credentialId i authenticatorData")
    cred_id = auth_data[55 : 55 + cred_id_len]
    cose_offset = 55 + cred_id_len
    cose_obj, _ = decode_cbor(auth_data, cose_offset)
    if not isinstance(cose_obj, dict):
        raise InvalidPasskeyPayloadError("COSE-nøkkel i authenticatorData er ikke et CBOR-kart")
    pem, alg = cose_key_to_public_key_pem(cose_obj)
    return ParsedAuthData(
        rp_id_hash=rp_id_hash,
        flags=flags,
        sign_count=sign_count,
        credential_id=cred_id,
        public_key_pem=pem,
        algorithm=alg,
    )


def verify_webauthn_signature(
    *,
    public_key_pem: str,
    algorithm: int,
    authenticator_data: bytes,
    client_data_json: bytes,
    signature: bytes,
) -> bool:
    """Verify WebAuthn assertion signature over ``authData || SHA256(clientDataJSON)``."""
    signed_data = authenticator_data + hashlib.sha256(client_data_json).digest()
    try:
        key = serialization.load_pem_public_key(public_key_pem.encode("ascii"))
    except (ValueError, TypeError, UnsupportedAlgorithm):
        return False

    try:
        if algorithm == COSE_ALG_ES256:
            if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(
                key.curve, ec.SECP256R1
            ):
                return False
            # Try ASN.1 DER first, then fall back to 64-byte IEEE P1363 so a raw
            # signature starting with 0x30 is never rejected (SEC-44).
            try:
                key.verify(signature, signed_data, ec.ECDSA(hashes.SHA256()))
                return True
            except (InvalidSignature, ValueError):
                p1363_der = p1363_ecdsa_to_der(signature)
                if p1363_der is None:
                    return False
                key.verify(p1363_der, signed_data, ec.ECDSA(hashes.SHA256()))
                return True
        if algorithm == COSE_ALG_RS256:
            if not isinstance(key, rsa.RSAPublicKey):
                return False
            key.verify(signature, signed_data, padding.PKCS1v15(), hashes.SHA256())
            return True
    except (InvalidSignature, ValueError, PasskeyVerificationError):
        return False
    return False


# --- RP ID & allowed origins --------------------------------------------------


def _safe_frontend_origin(settings: Settings) -> str | None:
    raw = settings.frontend_base_url.strip().rstrip("/")
    if not raw or raw == "*":
        return None
    if settings.environment == "production" and is_insecure_production_origin(raw):
        return None
    return raw


def resolve_rp_id(origin_header: str | None = None) -> str:
    """Determine the WebAuthn Relying Party ID (hostname) for this deployment.

    When a trusted portal subdomain (e.g. ``timelister.myntos.no`` or
    ``ansatt.myntos.no``) is a subdomain of ``frontend_base_url``
    (``myntos.no``), returns the parent registrable hostname so one passkey
    works across every Myntos portal. Untrusted ``Origin`` headers are ignored
    so callers cannot poison the ``rp_id`` persisted in ``PasskeyChallenge``.
    """
    settings = get_settings()
    safe_frontend = _safe_frontend_origin(settings)
    base_host = (urlparse(safe_frontend).hostname or "").lower() if safe_frontend else ""
    allowed = allowed_webauthn_origins()
    normalized_origin = origin_header.strip().rstrip("/").lower() if origin_header else None
    trusted_origin = (
        normalized_origin if normalized_origin and normalized_origin in allowed else None
    )
    if trusted_origin:
        origin_host = (urlparse(trusted_origin).hostname or "").lower()
        if (
            origin_host
            and base_host
            and (origin_host == base_host or origin_host.endswith(f".{base_host}"))
        ):
            return base_host
    candidates = [trusted_origin, safe_frontend, *settings.all_cors_origins]
    for raw in candidates:
        if not raw:
            continue
        parsed = urlparse(raw)
        if parsed.hostname:
            return parsed.hostname.lower()
    return "localhost"


def allowed_webauthn_origins(origin_header: str | None = None) -> frozenset[str]:
    """Allowed ``clientDataJSON.origin`` values derived from deployment settings."""
    del origin_header
    settings = get_settings()
    origins: set[str] = set()
    safe_frontend = _safe_frontend_origin(settings)
    for raw in (safe_frontend, *settings.all_cors_origins):
        if raw and raw != "*":
            origins.add(raw.strip().rstrip("/").lower())
    return frozenset(origins)


def _parse_client_data(
    client_data_b64: str,
    *,
    expected_type: str,
    allowed_origins: frozenset[str],
) -> tuple[bytes, str]:
    raw_bytes = b64url_decode(client_data_b64)
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise InvalidPasskeyPayloadError("clientDataJSON er ikke gyldig JSON") from exc
    if not isinstance(parsed, dict):
        raise InvalidPasskeyPayloadError("clientDataJSON må være et JSON-objekt")
    if parsed.get("type") != expected_type:
        raise PasskeyVerificationError(
            f"feil WebAuthn-type i clientDataJSON (forventet {expected_type})"
        )
    origin = parsed.get("origin")
    normalised_allowed = {o.strip().rstrip("/").lower() for o in allowed_origins}
    if not isinstance(origin, str) or origin.strip().rstrip("/").lower() not in normalised_allowed:
        raise PasskeyVerificationError("ugyldig opphav (origin) i WebAuthn-svar")
    if parsed.get("crossOrigin") not in (None, False):
        raise PasskeyVerificationError("crossOrigin WebAuthn-svar er ikke tillatt")
    challenge = parsed.get("challenge")
    if not isinstance(challenge, str) or not challenge.strip():
        raise InvalidPasskeyPayloadError("challenge mangler i clientDataJSON")
    return raw_bytes, challenge.strip()


# --- Registration & authentication service functions --------------------------


@dataclass(frozen=True)
class RegistrationOptions:
    """WebAuthn PublicKeyCredentialCreationOptions payload for the browser."""

    challenge: str
    rp_id: str
    rp_name: str
    user_id_b64: str
    user_email: str
    user_full_name: str
    exclude_credential_ids: list[str]
    timeout_ms: int = 300_000


@dataclass(frozen=True)
class LoginOptions:
    """WebAuthn PublicKeyCredentialRequestOptions payload for the browser."""

    challenge: str
    rp_id: str
    allow_credential_ids: list[str]
    timeout_ms: int = 300_000


async def _sweep_expired_challenges(db: AsyncSession, *, user_id: int | None) -> None:
    now = utc_now()
    stmt = delete(PasskeyChallenge).where(PasskeyChallenge.expires_at <= now)
    if user_id is not None:
        stmt = stmt.where(PasskeyChallenge.user_id == user_id)
    await db.execute(stmt)


async def list_user_passkeys(db: AsyncSession, user_id: int) -> list[PasskeyCredential]:
    """List active (non-revoked) passkeys for ``user_id``, newest first."""
    return list(
        await db.scalars(
            select(PasskeyCredential)
            .where(
                PasskeyCredential.user_id == user_id,
                PasskeyCredential.revoked_at.is_(None),
            )
            .order_by(PasskeyCredential.created_at.desc(), PasskeyCredential.id.desc())
        )
    )


async def begin_registration(
    db: AsyncSession,
    user: User,
    *,
    rp_id: str,
) -> RegistrationOptions:
    """Create a 5-minute WebAuthn registration challenge for ``user``."""
    if await identity_service.is_bankid_account(db, user.id):
        raise BankidAccountError(
            "kontoen logger inn med BankID og kan ikke legge til passnøkler. "
            "BankIDs vilkår forbyr å koble andre innloggingsmetoder til en BankID-konto."
        )
    existing = await list_user_passkeys(db, user.id)
    if len(existing) >= MAX_PASSKEYS_PER_USER:
        raise PasskeyLimitError(
            f"kontoen har allerede maks antall passnøkler ({MAX_PASSKEYS_PER_USER}). "
            "Fjern en gammel passnøkkel før du legger til en ny."
        )

    await _sweep_expired_challenges(db, user_id=user.id)
    now = utc_now()
    challenge = b64url_encode(secrets.token_bytes(32))
    db.add(
        PasskeyChallenge(
            user_id=user.id,
            challenge=challenge,
            purpose="register",
            rp_id=rp_id,
            created_at=now,
            expires_at=now + CHALLENGE_LIFETIME,
        )
    )
    await db.flush()
    return RegistrationOptions(
        challenge=challenge,
        rp_id=rp_id,
        rp_name="Myntos",
        user_id_b64=b64url_encode(str(user.id).encode("ascii")),
        user_email=user.email,
        user_full_name=user.full_name,
        exclude_credential_ids=[row.credential_id for row in existing],
    )


_MAX_CHALLENGE_LENGTH: Final[int] = 128


def _is_valid_challenge_token(value: str) -> bool:
    """Reject overlong or control-char WebAuthn challenges before querying PostgreSQL."""
    return 1 <= len(value) <= _MAX_CHALLENGE_LENGTH and not any(
        ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F for ch in value
    )


async def finish_registration(
    db: AsyncSession,
    user: User,
    *,
    credential_id: str,
    client_data_json_b64: str,
    attestation_object_b64: str,
    device_name: str,
    transports: Iterable[str] = (),
    allowed_origins: frozenset[str],
) -> PasskeyCredential:
    """Verify WebAuthn registration attestation and persist the passkey public key."""
    if await identity_service.is_bankid_account(db, user.id):
        raise BankidAccountError("kontoen logger inn med BankID og kan ikke bruke passnøkler")
    # Strip C0/C1/DEL control characters and Unicode line breaks (including NUL
    # bytes, which crash PostgreSQL UTF-8 text columns) before whitespace collapse.
    sanitized_name = "".join(
        " " if (ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F or ch in "\u0085\u2028\u2029") else ch
        for ch in device_name
    )
    cleaned_name = " ".join(sanitized_name.split()).strip()
    if not cleaned_name:
        raise InvalidPasskeyPayloadError("gi passnøkkelen et navn (for eksempel «MacBook Pro»)")

    _, challenge_str = _parse_client_data(
        client_data_json_b64,
        expected_type="webauthn.create",
        allowed_origins=allowed_origins,
    )
    if not _is_valid_challenge_token(challenge_str):
        raise PasskeyChallengeError(
            "registreringsutfordringen er ugyldig eller utløpt. Prøv igjen."
        )
    now = utc_now()
    challenge_row = await db.scalar(
        select(PasskeyChallenge).where(
            PasskeyChallenge.challenge == challenge_str,
            PasskeyChallenge.purpose == "register",
            PasskeyChallenge.user_id == user.id,
        )
    )
    if (
        challenge_row is None
        or challenge_row.consumed_at is not None
        or as_utc(challenge_row.expires_at) <= now
    ):
        raise PasskeyChallengeError(
            "registreringsutfordringen er ugyldig eller utløpt. Prøv igjen."
        )

    attestation_bytes = b64url_decode(attestation_object_b64)
    att_obj, _ = decode_cbor(attestation_bytes)
    if not isinstance(att_obj, dict) or not isinstance(att_obj.get("authData"), bytes):
        raise InvalidPasskeyPayloadError("attestationObject mangler gyldig authData")

    parsed_auth = parse_auth_data(att_obj["authData"], expect_attested_credential=True)
    expected_rp_hash = hashlib.sha256(challenge_row.rp_id.encode("utf-8")).digest()
    if not hmac.compare_digest(parsed_auth.rp_id_hash, expected_rp_hash):
        raise PasskeyVerificationError("rpIdHash stemmer ikke med forventet domene")
    if not parsed_auth.user_present:
        raise PasskeyVerificationError("brukerbekreftelse (UP) mangler i WebAuthn-svar")
    if not parsed_auth.user_verified:
        raise PasskeyVerificationError(
            "registrering av passnøkkel krever brukerverifisering (PIN eller biometri)"
        )

    assert parsed_auth.credential_id is not None  # noqa: S101
    assert parsed_auth.public_key_pem is not None  # noqa: S101
    assert parsed_auth.algorithm is not None  # noqa: S101

    canonical_cred_id = b64url_encode(parsed_auth.credential_id)
    submitted_cred_id = b64url_encode(b64url_decode(credential_id))
    if not hmac.compare_digest(canonical_cred_id, submitted_cred_id):
        raise PasskeyVerificationError("credentialId samsvarer ikke med authenticatorData")

    # Serialize against concurrent BankID switches and parallel registrations
    # on the same account before checking BankID exclusivity and the passkey cap.
    locked_user = await db.scalar(
        select(User)
        .where(User.id == user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_user is None or not locked_user.is_active or locked_user.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    if await identity_service.is_bankid_account(db, user.id):
        raise BankidAccountError("kontoen logger inn med BankID og kan ikke bruke passnøkler")

    dup = await db.scalar(
        select(PasskeyCredential.id).where(PasskeyCredential.credential_id == canonical_cred_id)
    )
    if dup is not None:
        raise DuplicatePasskeyError("denne passnøkkelen er allerede registrert")

    # Re-check the per-user passkey cap under lock so parallel
    # begin_registration calls cannot register past MAX_PASSKEYS_PER_USER.
    if len(await list_user_passkeys(db, user.id)) >= MAX_PASSKEYS_PER_USER:
        raise PasskeyLimitError(
            f"kontoen har allerede maks antall passnøkler ({MAX_PASSKEYS_PER_USER}). "
            "Fjern en gammel passnøkkel før du legger til en ny."
        )

    # Atomically spend the single-use registration challenge.
    spent = await db.execute(
        update(PasskeyChallenge)
        .where(PasskeyChallenge.id == challenge_row.id, PasskeyChallenge.consumed_at.is_(None))
        .values(consumed_at=now)
    )
    if getattr(spent, "rowcount", 0) != 1:
        raise PasskeyChallengeError("registreringsutfordringen er allerede brukt")

    clean_transports = ",".join(
        sorted(
            {
                token
                for raw_t in transports
                if (
                    token := "".join(
                        ch
                        for ch in raw_t.strip().lower()
                        if ch.isascii() and (ch.isalnum() or ch == "-")
                    )[:32]
                )
            }
        )
    )[:120]
    cred = PasskeyCredential(
        user_id=user.id,
        credential_id=canonical_cred_id,
        public_key_pem=parsed_auth.public_key_pem,
        algorithm=parsed_auth.algorithm,
        sign_count=parsed_auth.sign_count,
        device_name=cleaned_name[:120],
        transports=clean_transports,
        created_at=now,
    )
    db.add(cred)
    try:
        await db.flush()
    except IntegrityError as exc:
        raise DuplicatePasskeyError("denne passnøkkelen er allerede registrert") from exc
    return cred


async def revoke_passkey(db: AsyncSession, *, user_id: int, passkey_id: int) -> None:
    """Revoke one active passkey owned by ``user_id``.

    Purges pending ``PasskeyChallenge`` rows for ``user_id`` and clears
    passkey-derived ``UserSession.mfa_verified_at`` markers so a revoked
    passkey can never continue satisfying a company's mandatory 2FA policy
    (neither when TOTP is also enabled on the account nor via a stale
    enrollment-upgraded session if another passkey is later added).
    """
    # Lock User first (matching finish_registration / finish_login / totp_service)
    # to serialize against concurrent registrations and TOTP state transitions.
    await db.execute(select(User.id).where(User.id == user_id).with_for_update())
    row = await db.scalar(
        select(PasskeyCredential).where(
            PasskeyCredential.id == passkey_id,
            PasskeyCredential.user_id == user_id,
            PasskeyCredential.revoked_at.is_(None),
        )
    )
    if row is None:
        raise PasskeyNotFoundError("fant ingen slik aktiv passnøkkel på kontoen din")
    row.revoked_at = utc_now()
    await db.execute(delete(PasskeyChallenge).where(PasskeyChallenge.user_id == user_id))

    has_confirmed_totp = (
        await db.scalar(
            select(UserTotp.id).where(
                UserTotp.user_id == user_id,
                UserTotp.confirmed_at.is_not(None),
            )
        )
        is not None
    )
    session_filter = (
        UserSession.auth_method == "passkey"
        if has_confirmed_totp
        else or_(UserSession.auth_method.is_(None), UserSession.auth_method != "bankid")
    )
    await db.execute(
        update(UserSession)
        .where(
            UserSession.user_id == user_id,
            UserSession.revoked_at.is_(None),
            UserSession.mfa_verified_at.is_not(None),
            session_filter,
        )
        .values(mfa_verified_at=None)
        .execution_options(synchronize_session="fetch")
    )
    await db.flush()


async def begin_login(
    db: AsyncSession,
    *,
    rp_id: str,
    email: str | None = None,
) -> LoginOptions:
    """Create a 5-minute WebAuthn authentication challenge.

    Never returns real ``allowCredentials`` and never binds ``user_id`` from an
    unauthenticated ``email`` hint so neither ``begin_login`` nor
    ``finish_login`` can be used as an account or credential-id enumeration
    oracle (SEC-21); browsers use discoverable passkeys instead.
    """
    del email
    now = utc_now()
    # Keep unauthenticated login-challenge rows bounded by pruning expired rows.
    await db.execute(
        delete(PasskeyChallenge).where(
            PasskeyChallenge.purpose == "login",
            PasskeyChallenge.expires_at <= now,
        )
    )
    challenge = b64url_encode(secrets.token_bytes(32))
    db.add(
        PasskeyChallenge(
            user_id=None,
            challenge=challenge,
            purpose="login",
            rp_id=rp_id,
            created_at=now,
            expires_at=now + CHALLENGE_LIFETIME,
        )
    )
    await db.flush()
    return LoginOptions(
        challenge=challenge,
        rp_id=rp_id,
        allow_credential_ids=[],
    )


async def _consume_failed_login_challenge(
    db: AsyncSession, challenge_id: int, now: datetime
) -> None:
    """Spend a login challenge on verification failure so it cannot be re-probed (SEC-21)."""
    await db.execute(
        update(PasskeyChallenge)
        .where(PasskeyChallenge.id == challenge_id, PasskeyChallenge.consumed_at.is_(None))
        .values(consumed_at=now)
    )
    await db.commit()


async def finish_login(
    db: AsyncSession,
    *,
    credential_id: str,
    client_data_json_b64: str,
    authenticator_data_b64: str,
    signature_b64: str,
    allowed_origins: frozenset[str],
) -> User:
    """Verify a WebAuthn assertion and return the authenticated :class:`User`."""
    client_data_bytes, challenge_str = _parse_client_data(
        client_data_json_b64,
        expected_type="webauthn.get",
        allowed_origins=allowed_origins,
    )
    if not _is_valid_challenge_token(challenge_str):
        raise PasskeyChallengeError("innloggingsutfordringen er ugyldig eller utløpt. Prøv igjen.")
    now = utc_now()
    challenge_row = await db.scalar(
        select(PasskeyChallenge).where(
            PasskeyChallenge.challenge == challenge_str,
            PasskeyChallenge.purpose == "login",
        )
    )
    if (
        challenge_row is None
        or challenge_row.consumed_at is not None
        or as_utc(challenge_row.expires_at) <= now
    ):
        raise PasskeyChallengeError("innloggingsutfordringen er ugyldig eller utløpt. Prøv igjen.")
    challenge_id = challenge_row.id

    # Decode and validate the entire WebAuthn assertion payload (base64url,
    # authenticatorData, rpIdHash, UP, UV, signature encoding) BEFORE looking up
    # ``PasskeyCredential`` so malformed payloads or missing flags cannot create
    # a 422-vs-401 credential-existence oracle (SEC-21).
    canonical_cred_id = b64url_encode(b64url_decode(credential_id))
    auth_data_bytes = b64url_decode(authenticator_data_b64)
    parsed_auth = parse_auth_data(auth_data_bytes, expect_attested_credential=False)
    sig_bytes = b64url_decode(signature_b64)

    expected_rp_hash = hashlib.sha256(challenge_row.rp_id.encode("utf-8")).digest()
    if not hmac.compare_digest(parsed_auth.rp_id_hash, expected_rp_hash):
        await _consume_failed_login_challenge(db, challenge_id, now)
        raise PasskeyVerificationError("rpIdHash stemmer ikke med forventet domene")
    if not parsed_auth.user_present:
        await _consume_failed_login_challenge(db, challenge_id, now)
        raise PasskeyVerificationError("brukerbekreftelse (UP) mangler i WebAuthn-svar")
    if not parsed_auth.user_verified:
        await _consume_failed_login_challenge(db, challenge_id, now)
        raise PasskeyVerificationError(
            "passnøkkel-innlogging krever brukerverifisering (PIN eller biometri)"
        )

    cred = await db.scalar(
        select(PasskeyCredential).where(
            PasskeyCredential.credential_id == canonical_cred_id,
            PasskeyCredential.revoked_at.is_(None),
        )
    )
    if cred is None:
        await _consume_failed_login_challenge(db, challenge_id, now)
        raise PasskeyVerificationError("ukjent eller tilbakekalt passnøkkel")

    if not verify_webauthn_signature(
        public_key_pem=cred.public_key_pem,
        algorithm=cred.algorithm,
        authenticator_data=auth_data_bytes,
        client_data_json=client_data_bytes,
        signature=sig_bytes,
    ):
        await _consume_failed_login_challenge(db, challenge_id, now)
        raise PasskeyVerificationError("ugyldig WebAuthn-signatur for passnøkkelen")
    if challenge_row.user_id is not None and cred.user_id != challenge_row.user_id:
        await _consume_failed_login_challenge(db, challenge_id, now)
        raise PasskeyVerificationError("ugyldig WebAuthn-signatur for passnøkkelen")

    # Anti-cloning monotonic counter check (WebAuthn §7.2: 0 -> 0 is permitted for synced passkeys).
    if (cred.sign_count > 0 or parsed_auth.sign_count > 0) and (
        parsed_auth.sign_count <= cred.sign_count
    ):
        await _consume_failed_login_challenge(db, challenge_id, now)
        raise PasskeyVerificationError(
            "signaturtelleren økte ikke (mulig klonet sikkerhetsnøkkel). Passnøkkelen ble avvist."
        )

    spent = await db.execute(
        update(PasskeyChallenge)
        .where(PasskeyChallenge.id == challenge_id, PasskeyChallenge.consumed_at.is_(None))
        .values(consumed_at=now)
    )
    if getattr(spent, "rowcount", 0) != 1:
        raise PasskeyChallengeError("innloggingsutfordringen er allerede brukt")

    # Lock the User row BEFORE locking PasskeyCredential (matching link_provider,
    # finish_registration, totp_service, and biometric_service) to avoid AB-BA
    # deadlocks against concurrent BankID switches and ensure fresh account state.
    user = await db.scalar(
        select(User)
        .where(User.id == cred.user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if user is None or not user.is_active or user.deleted_at is not None:
        await db.rollback()
        await _consume_failed_login_challenge(db, challenge_id, now)
        raise AccountDisabledError("kontoen er deaktivert")
    if await identity_service.is_bankid_account(db, user.id):
        await db.rollback()
        await _consume_failed_login_challenge(db, challenge_id, now)
        raise BankidAccountError("kontoen logger inn med BankID")

    # Re-lock the credential row and atomically guard revocation + monotonic
    # sign_count so concurrent revocation or cloned-key replays cannot race past
    # the initial unlocked read.
    locked_cred = await db.scalar(
        select(PasskeyCredential)
        .where(PasskeyCredential.id == cred.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_cred is None or locked_cred.revoked_at is not None:
        await db.rollback()
        await _consume_failed_login_challenge(db, challenge_id, now)
        raise PasskeyVerificationError("ukjent eller tilbakekalt passnøkkel")
    if (locked_cred.sign_count > 0 or parsed_auth.sign_count > 0) and (
        parsed_auth.sign_count <= locked_cred.sign_count
    ):
        await db.rollback()
        await _consume_failed_login_challenge(db, challenge_id, now)
        raise PasskeyVerificationError(
            "signaturtelleren økte ikke (mulig klonet sikkerhetsnøkkel). Passnøkkelen ble avvist."
        )
    cred_guards = [
        PasskeyCredential.id == locked_cred.id,
        PasskeyCredential.revoked_at.is_(None),
        (
            PasskeyCredential.sign_count == 0
            if parsed_auth.sign_count == 0
            else PasskeyCredential.sign_count < parsed_auth.sign_count
        ),
    ]
    updated_cred = await db.execute(
        update(PasskeyCredential)
        .where(*cred_guards)
        .values(sign_count=parsed_auth.sign_count, last_used_at=now)
        .execution_options(synchronize_session=False)
    )
    if getattr(updated_cred, "rowcount", 0) != 1:
        await db.rollback()
        await _consume_failed_login_challenge(db, challenge_id, now)
        raise PasskeyVerificationError("ukjent eller tilbakekalt passnøkkel")
    locked_cred.sign_count = parsed_auth.sign_count
    locked_cred.last_used_at = now
    user.last_login_at = now
    user.failed_login_attempts = 0
    user.locked_until = None
    await db.flush()
    return user

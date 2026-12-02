"""Pure-Python WebAuthn (FIDO2 Passkeys) verification and company 2FA policy.

Implements a minimal RFC 8949 CBOR decoder, RFC 8152 COSE_Key decoder
(``-7`` ES256 / NIST P-256 and ``-257`` RS256), WebAuthn ``authenticatorData``
and ``clientDataJSON`` checks, signature verification via ``cryptography``,
single-use challenge consumption, and per-company mandatory 2FA compliance
evaluation — with ZERO extra pip dependencies.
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

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.passkey_models import (
    CompanySecurityPolicy,
    PasskeyChallenge,
    PasskeyCredential,
)
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.errors import (
    AccountDisabledError,
    BankidAccountError,
    TwoFactorRequiredError,
)
from myntos.domain.identity.models import (
    CompanyMembership,
    OrganizationRole,
    User,
    UserTotp,
)
from myntos.domain.ledger.models import Company

COSE_ALG_ES256: Final[int] = -7
COSE_ALG_RS256: Final[int] = -257
SUPPORTED_COSE_ALGORITHMS: Final[frozenset[int]] = frozenset({COSE_ALG_ES256, COSE_ALG_RS256})

CHALLENGE_LIFETIME: Final[timedelta] = timedelta(minutes=5)
MAX_PASSKEYS_PER_USER: Final[int] = 15
_MAX_CBOR_DEPTH: Final[int] = 32
_MAX_PAYLOAD_BYTES: Final[int] = 64 * 1024
_FLAG_USER_PRESENT: Final[int] = 0x01
_FLAG_USER_VERIFIED: Final[int] = 0x04
_FLAG_ATTESTED_CREDENTIAL_DATA: Final[int] = 0x40
_P256_RAW_SIG_BYTES: Final[int] = 64

PRIVILEGED_2FA_ROLES: Final[frozenset[OrganizationRole]] = frozenset(
    {
        OrganizationRole.REVISOR,
        OrganizationRole.ADMIN,
        OrganizationRole.OWNER,
    }
)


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
            if not isinstance(key, (int, str, bytes)):
                raise InvalidPasskeyPayloadError("ugyldig nøkkeltype i CBOR-kart")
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
    if not isinstance(alg, int) or alg not in SUPPORTED_COSE_ALGORITHMS:
        raise InvalidPasskeyPayloadError(
            "passnøkkel-algoritmen støttes ikke (støtter ES256/-7 og RS256/-257)"
        )

    if alg == COSE_ALG_ES256:
        crv = cose_map.get(-1)
        x_raw = cose_map.get(-2)
        y_raw = cose_map.get(-3)
        if kty != 2 or crv != 1:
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
    if kty != 3 or not isinstance(n_raw, bytes) or not isinstance(e_raw, bytes):
        raise InvalidPasskeyPayloadError("ugyldig COSE RSA-nøkkel")
    if len(e_raw) < 1:
        raise InvalidPasskeyPayloadError("ugyldig RSA-eksponent")
    n_int = int.from_bytes(n_raw, "big")
    e_int = int.from_bytes(e_raw, "big")
    if not (2048 <= n_int.bit_length() <= 8192):
        raise InvalidPasskeyPayloadError("RSA-nøkkel må være mellom 2048 og 8192 bit")
    if e_int < 3 or e_int % 2 == 0:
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
    if cred_id_len == 0 or 55 + cred_id_len >= len(auth_data):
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


def _p1363_ecdsa_to_der(raw_sig: bytes) -> bytes | None:
    if len(raw_sig) != _P256_RAW_SIG_BYTES:
        return None
    r = int.from_bytes(raw_sig[:32], "big")
    s = int.from_bytes(raw_sig[32:], "big")
    if r == 0 or s == 0:
        return None
    return encode_dss_signature(r, s)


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
    except (ValueError, TypeError):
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
                p1363_der = _p1363_ecdsa_to_der(signature)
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


def resolve_rp_id(origin_header: str | None = None) -> str:
    """Determine the WebAuthn Relying Party ID (hostname) for this deployment.

    When a trusted portal subdomain (e.g. ``timelister.myntos.no`` or
    ``ansatt.myntos.no``) is a subdomain of ``frontend_base_url``
    (``myntos.no``), returns the parent registrable hostname so one passkey
    works across every Myntos portal. Untrusted ``Origin`` headers are ignored
    so callers cannot poison the ``rp_id`` persisted in ``PasskeyChallenge``.
    """
    settings = get_settings()
    base_host = (urlparse(settings.frontend_base_url).hostname or "").lower()
    allowed = allowed_webauthn_origins()
    trusted_origin = (
        origin_header.rstrip("/")
        if origin_header and origin_header.rstrip("/") in allowed
        else None
    )
    if trusted_origin:
        origin_host = (urlparse(trusted_origin).hostname or "").lower()
        if (
            origin_host
            and base_host
            and (origin_host == base_host or origin_host.endswith(f".{base_host}"))
        ):
            return base_host
    candidates = [trusted_origin, settings.frontend_base_url, *settings.all_cors_origins]
    for raw in candidates:
        if not raw:
            continue
        parsed = urlparse(raw)
        if parsed.hostname:
            return parsed.hostname.lower()
    return "localhost"


def allowed_webauthn_origins(origin_header: str | None = None) -> frozenset[str]:
    """Allowed ``clientDataJSON.origin`` values derived from deployment settings."""
    settings = get_settings()
    origins: set[str] = set()
    for raw in (settings.frontend_base_url, *settings.all_cors_origins):
        if raw and raw != "*":
            origins.add(raw.rstrip("/"))
    if origin_header and origin_header.rstrip("/") in origins:
        origins.add(origin_header.rstrip("/"))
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
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InvalidPasskeyPayloadError("clientDataJSON er ikke gyldig JSON") from exc
    if not isinstance(parsed, dict):
        raise InvalidPasskeyPayloadError("clientDataJSON må være et JSON-objekt")
    if parsed.get("type") != expected_type:
        raise PasskeyVerificationError(
            f"feil WebAuthn-type i clientDataJSON (forventet {expected_type})"
        )
    origin = parsed.get("origin")
    if not isinstance(origin, str) or origin.rstrip("/") not in allowed_origins:
        raise PasskeyVerificationError("ugyldig opphav (origin) i WebAuthn-svar")
    if parsed.get("crossOrigin") is True:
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


async def has_active_passkey(db: AsyncSession, user_id: int) -> bool:
    """Return True if ``user_id`` holds at least one non-revoked passkey."""
    found = await db.scalar(
        select(PasskeyCredential.id)
        .where(
            PasskeyCredential.user_id == user_id,
            PasskeyCredential.revoked_at.is_(None),
        )
        .limit(1)
    )
    return found is not None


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
    cleaned_name = " ".join(device_name.split()).strip()
    if not cleaned_name:
        raise InvalidPasskeyPayloadError("gi passnøkkelen et navn (for eksempel «MacBook Pro»)")

    _, challenge_str = _parse_client_data(
        client_data_json_b64,
        expected_type="webauthn.create",
        allowed_origins=allowed_origins,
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

    dup = await db.scalar(
        select(PasskeyCredential.id).where(PasskeyCredential.credential_id == canonical_cred_id)
    )
    if dup is not None:
        raise DuplicatePasskeyError("denne passnøkkelen er allerede registrert")

    # Atomically spend the single-use registration challenge.
    spent = await db.execute(
        update(PasskeyChallenge)
        .where(PasskeyChallenge.id == challenge_row.id, PasskeyChallenge.consumed_at.is_(None))
        .values(consumed_at=now)
    )
    if getattr(spent, "rowcount", 0) != 1:
        raise PasskeyChallengeError("registreringsutfordringen er allerede brukt")

    clean_transports = ",".join(sorted({t.strip().lower() for t in transports if t.strip()}))[:120]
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
    await db.flush()
    return cred


async def revoke_passkey(db: AsyncSession, *, user_id: int, passkey_id: int) -> None:
    """Revoke one active passkey owned by ``user_id``."""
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
    await db.flush()


async def begin_login(
    db: AsyncSession,
    *,
    rp_id: str,
    email: str | None = None,
) -> LoginOptions:
    """Create a 5-minute WebAuthn authentication challenge.

    Never returns real ``allowCredentials`` for unauthenticated callers so the
    endpoint cannot be used as an account or credential-id enumeration oracle
    (SEC-21); browsers use discoverable passkeys instead.
    """
    target_user_id: int | None = None
    if email is not None and email.strip():
        norm = identity_service.normalise_email(email)
        user = await db.scalar(
            select(User).where(
                User.email == norm,
                User.is_active.is_(True),
                User.deleted_at.is_(None),
            )
        )
        if user is not None:
            target_user_id = user.id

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
            user_id=target_user_id,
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

    canonical_cred_id = b64url_encode(b64url_decode(credential_id))
    cred = await db.scalar(
        select(PasskeyCredential).where(
            PasskeyCredential.credential_id == canonical_cred_id,
            PasskeyCredential.revoked_at.is_(None),
        )
    )
    if cred is None:
        await _consume_failed_login_challenge(db, challenge_row.id, now)
        raise PasskeyVerificationError("ukjent eller tilbakekalt passnøkkel")
    if challenge_row.user_id is not None and cred.user_id != challenge_row.user_id:
        await _consume_failed_login_challenge(db, challenge_row.id, now)
        raise PasskeyVerificationError("passnøkkelen tilhører ikke denne kontoen")

    # Verify the cryptographic WebAuthn assertion BEFORE checking account state
    # so an unauthenticated caller holding only a credential_id cannot probe
    # whether an account is active or uses BankID (SEC-21).
    auth_data_bytes = b64url_decode(authenticator_data_b64)
    parsed_auth = parse_auth_data(auth_data_bytes, expect_attested_credential=False)
    expected_rp_hash = hashlib.sha256(challenge_row.rp_id.encode("utf-8")).digest()
    if not hmac.compare_digest(parsed_auth.rp_id_hash, expected_rp_hash):
        await _consume_failed_login_challenge(db, challenge_row.id, now)
        raise PasskeyVerificationError("rpIdHash stemmer ikke med forventet domene")
    if not parsed_auth.user_present:
        await _consume_failed_login_challenge(db, challenge_row.id, now)
        raise PasskeyVerificationError("brukerbekreftelse (UP) mangler i WebAuthn-svar")
    if not parsed_auth.user_verified:
        await _consume_failed_login_challenge(db, challenge_row.id, now)
        raise PasskeyVerificationError(
            "passnøkkel-innlogging krever brukerverifisering (PIN eller biometri)"
        )

    sig_bytes = b64url_decode(signature_b64)
    if not verify_webauthn_signature(
        public_key_pem=cred.public_key_pem,
        algorithm=cred.algorithm,
        authenticator_data=auth_data_bytes,
        client_data_json=client_data_bytes,
        signature=sig_bytes,
    ):
        await _consume_failed_login_challenge(db, challenge_row.id, now)
        raise PasskeyVerificationError("ugyldig WebAuthn-signatur for passnøkkelen")

    # Anti-cloning monotonic counter check (WebAuthn §7.2: 0 -> 0 is permitted for synced passkeys).
    if (cred.sign_count > 0 or parsed_auth.sign_count > 0) and (
        parsed_auth.sign_count <= cred.sign_count
    ):
        await _consume_failed_login_challenge(db, challenge_row.id, now)
        raise PasskeyVerificationError(
            "signaturtelleren økte ikke (mulig klonet sikkerhetsnøkkel). Passnøkkelen ble avvist."
        )

    spent = await db.execute(
        update(PasskeyChallenge)
        .where(PasskeyChallenge.id == challenge_row.id, PasskeyChallenge.consumed_at.is_(None))
        .values(consumed_at=now)
    )
    if getattr(spent, "rowcount", 0) != 1:
        raise PasskeyChallengeError("innloggingsutfordringen er allerede brukt")

    user = await db.get(User, cred.user_id)
    if user is None or not user.is_active or user.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    if await identity_service.is_bankid_account(db, user.id):
        raise BankidAccountError("kontoen logger inn med BankID")

    cred.sign_count = parsed_auth.sign_count
    cred.last_used_at = now
    user.last_login_at = now
    user.failed_login_attempts = 0
    user.locked_until = None
    await db.flush()
    return user


# --- Mandatory 2FA policy per company -----------------------------------------


@dataclass(frozen=True)
class TwoFactorCompliance:
    """Result of evaluating one user against a company's mandatory 2FA policy."""

    company_id: int
    user_id: int
    role: str | None
    policy_require_2fa_all: bool
    policy_require_2fa_accountants: bool
    required: bool
    compliant: bool
    has_totp: bool
    has_passkey: bool
    is_bankid: bool


@dataclass(frozen=True)
class CompanyTwoFactorSummary:
    """Aggregated 2FA policy compliance counts across every member of a company."""

    total_members: int
    required_members: int
    compliant_required_members: int
    non_compliant_required_members: int


async def get_company_security_policy(
    db: AsyncSession, *, company: Company
) -> CompanySecurityPolicy | None:
    """Load the company's security policy, or ``None`` if using defaults (both False)."""
    row: CompanySecurityPolicy | None = await db.scalar(
        select(CompanySecurityPolicy).where(CompanySecurityPolicy.company_id == company.id)
    )
    return row


async def upsert_company_security_policy(
    db: AsyncSession,
    *,
    company: Company,
    require_2fa_all: bool,
    require_2fa_accountants: bool,
    updated_by_user_id: int | None,
) -> CompanySecurityPolicy:
    """Create or update the mandatory 2FA policy for ``company``."""
    row = await get_company_security_policy(db, company=company)
    now = utc_now()
    if row is None:
        row = CompanySecurityPolicy(
            company_id=company.id,
            require_2fa_all=require_2fa_all,
            require_2fa_accountants=require_2fa_accountants,
            updated_by_user_id=updated_by_user_id,
            updated_at=now,
        )
        db.add(row)
    else:
        row.require_2fa_all = require_2fa_all
        row.require_2fa_accountants = require_2fa_accountants
        row.updated_by_user_id = updated_by_user_id
        row.updated_at = now
    await db.flush()
    return row


async def evaluate_company_2fa_compliance(
    db: AsyncSession, company: Company, user: User
) -> TwoFactorCompliance:
    """Evaluate whether ``user`` satisfies ``company``'s mandatory 2FA policy.

    A user satisfies 2FA if they have confirmed TOTP, at least one active
    WebAuthn passkey, or sign in exclusively with Norwegian BankID.
    """
    policy = await get_company_security_policy(db, company=company)
    req_all = bool(policy.require_2fa_all) if policy is not None else False
    req_acc = bool(policy.require_2fa_accountants) if policy is not None else False

    membership = await db.scalar(
        select(CompanyMembership).where(
            CompanyMembership.company_id == company.id,
            CompanyMembership.user_id == user.id,
        )
    )
    role = membership.role if membership is not None else None
    required = req_all or (req_acc and role in PRIVILEGED_2FA_ROLES)

    totp_id = await db.scalar(
        select(UserTotp.id).where(UserTotp.user_id == user.id, UserTotp.confirmed_at.is_not(None))
    )
    has_totp = totp_id is not None
    has_pk = await has_active_passkey(db, user.id)
    is_bankid = await identity_service.is_bankid_account(db, user.id)
    satisfied = has_totp or has_pk or is_bankid

    return TwoFactorCompliance(
        company_id=company.id,
        user_id=user.id,
        role=role.value if role is not None else None,
        policy_require_2fa_all=req_all,
        policy_require_2fa_accountants=req_acc,
        required=required,
        compliant=(not required) or satisfied,
        has_totp=has_totp,
        has_passkey=has_pk,
        is_bankid=is_bankid,
    )


async def assert_company_2fa_satisfied(db: AsyncSession, company: Company, user: User) -> None:
    """Raise :class:`TwoFactorRequiredError` if ``company`` mandates 2FA and ``user`` lacks it.

    Fast path: returns immediately when the company has no active 2FA policy.
    """
    policy = await get_company_security_policy(db, company=company)
    if policy is None or not (policy.require_2fa_all or policy.require_2fa_accountants):
        return
    compliance = await evaluate_company_2fa_compliance(db, company, user)
    if compliance.required and not compliance.compliant:
        raise TwoFactorRequiredError(
            "selskapet krever tofaktorautentisering (TOTP, passnøkkel eller BankID) "
            "før du kan åpne regnskapet. Sett opp 2FA under «Din konto»."
        )


async def summarize_company_2fa_compliance(
    db: AsyncSession, company: Company
) -> CompanyTwoFactorSummary:
    """Summarize mandatory 2FA compliance across every active member of ``company``."""
    policy = await get_company_security_policy(db, company=company)
    req_all = bool(policy.require_2fa_all) if policy is not None else False
    req_acc = bool(policy.require_2fa_accountants) if policy is not None else False

    memberships = list(
        await db.scalars(
            select(CompanyMembership).where(CompanyMembership.company_id == company.id)
        )
    )
    if not memberships:
        return CompanyTwoFactorSummary(0, 0, 0, 0)

    user_ids = [m.user_id for m in memberships]
    totp_users = set(
        (
            await db.scalars(
                select(UserTotp.user_id).where(
                    UserTotp.user_id.in_(user_ids),
                    UserTotp.confirmed_at.is_not(None),
                )
            )
        ).all()
    )
    passkey_users = set(
        (
            await db.scalars(
                select(PasskeyCredential.user_id)
                .where(
                    PasskeyCredential.user_id.in_(user_ids),
                    PasskeyCredential.revoked_at.is_(None),
                )
                .distinct()
            )
        ).all()
    )

    required_count = 0
    compliant_required = 0
    for m in memberships:
        is_req = req_all or (req_acc and m.role in PRIVILEGED_2FA_ROLES)
        if not is_req:
            continue
        required_count += 1
        has_factor = (
            m.user_id in totp_users
            or m.user_id in passkey_users
            or await identity_service.is_bankid_account(db, m.user_id)
        )
        if has_factor:
            compliant_required += 1

    return CompanyTwoFactorSummary(
        total_members=len(memberships),
        required_members=required_count,
        compliant_required_members=compliant_required,
        non_compliant_required_members=required_count - compliant_required,
    )

"""RFC 6238 TOTP (HMAC-SHA1, 6 digits, 30s) and single-use recovery codes.

No third-party OTP library is used: RFC 4226 / RFC 6238 is ~30 lines of stdlib
``hmac``, ``hashlib``, ``struct`` and ``base64``. Keeping it here avoids a
dependency for a small, fixed standard and makes replay and skew behaviour
explicit.

Secrets at rest are encrypted with Fernet under ``TOTP_ENCRYPTION_KEY``, using
the same fail-closed pattern as :mod:`myntos.auth.idporten.vault`: with no key
configured, TOTP is unavailable rather than downgraded to plaintext. Neither
TOTP secrets, generated codes, nor recovery codes are ever logged.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import struct
from datetime import datetime
from urllib.parse import quote

from cryptography.fernet import Fernet, InvalidToken

from myntos.auth.tokens import hash_token
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.identity.errors import TotpNotAvailableError

TOTP_ISSUER = "Myntos"
TOTP_DIGITS = 6
TOTP_PERIOD_SECONDS = 30
# Accept the current 30-second window and one step on either side to tolerate
# modest clock drift on phones.
TOTP_SKEW_STEPS = 1
# 160-bit shared secret, matching SHA-1 block output size (RFC 4226 / RFC 6238).
TOTP_SECRET_BYTES = 20

# Eight one-time recovery codes per account, 10 characters from a 32-symbol
# alphabet without visually ambiguous characters (0/O, 1/I/L): 50 bits of
# entropy per code, displayed as XXXXX-XXXXX.
RECOVERY_CODE_COUNT = 8
RECOVERY_CODE_LENGTH = 10
_RECOVERY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

_SEPARATOR_RE = re.compile(r"[\s-]+")


def _cipher(settings: Settings | None = None) -> Fernet:
    settings = settings or get_settings()
    key = settings.totp_encryption_key.strip()
    if not key:
        raise TotpNotAvailableError(
            "tofaktorautentisering er ikke slått på i denne installasjonen (TOTP_ENCRYPTION_KEY "
            "mangler)"
        )
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, TypeError, UnicodeEncodeError) as error:
        raise TotpNotAvailableError(
            "tofaktorautentisering er feilkonfigurert i denne installasjonen"
        ) from error


def is_totp_configured(settings: Settings | None = None) -> bool:
    """Whether ``TOTP_ENCRYPTION_KEY`` holds a valid Fernet key."""
    try:
        _cipher(settings)
    except TotpNotAvailableError:
        return False
    return True


def seal_secret(secret_b32: str, *, settings: Settings | None = None) -> bytes:
    """Encrypt a Base32 TOTP secret for storage in ``user_totp``."""
    return _cipher(settings).encrypt(secret_b32.encode("ascii"))


def open_secret(blob: bytes, *, settings: Settings | None = None) -> str:
    """Decrypt a stored TOTP secret.

    A blob that fails decryption raises :class:`TotpNotAvailableError` instead
    of returning ``None``: silently failing open or pretending 2FA is off when
    the key changed would turn a configuration error into a 2FA bypass.
    """
    try:
        return _cipher(settings).decrypt(blob).decode("ascii")
    except (InvalidToken, UnicodeDecodeError) as error:
        raise TotpNotAvailableError(
            "vi kunne ikke lese tofaktoroppsettet ditt. Kontakt den som drifter installasjonen."
        ) from error


def generate_totp_secret() -> str:
    """Generate a fresh 160-bit TOTP secret encoded as unpadded uppercase Base32."""
    return base64.b32encode(secrets.token_bytes(TOTP_SECRET_BYTES)).decode("ascii").rstrip("=")


def decode_base32_secret(secret_b32: str) -> bytes:
    """Decode an uppercase/lowercase Base32 secret with or without ``=`` padding."""
    cleaned = _SEPARATOR_RE.sub("", secret_b32).upper()
    padding = (-len(cleaned)) % 8
    return base64.b32decode(cleaned + ("=" * padding), casefold=False)


def build_otpauth_uri(*, email: str, secret: str, issuer: str = TOTP_ISSUER) -> str:
    """Build a standard ``otpauth://totp/...`` provisioning URI for authenticator apps.

    The URI is rendered into a QR code locally on the page so the secret never
    crosses a third-party image service.
    """
    account_label = quote(email, safe="@._+-")
    issuer_label = quote(issuer, safe="")
    return (
        f"otpauth://totp/{issuer_label}:{account_label}"
        f"?secret={secret}&issuer={issuer_label}"
        f"&algorithm=SHA1&digits={TOTP_DIGITS}&period={TOTP_PERIOD_SECONDS}"
    )


def time_step(now: datetime | None = None, *, period: int = TOTP_PERIOD_SECONDS) -> int:
    """The integer TOTP time counter for ``now`` (UTC)."""
    instant = as_utc(now) if now is not None else utc_now()
    return int(instant.timestamp()) // period


def hotp(secret_bytes: bytes, counter: int, *, digits: int = TOTP_DIGITS) -> str:
    """Compute an RFC 4226 HMAC-SHA1 HOTP value of ``digits`` decimal digits."""
    if counter < 0:
        raise ValueError("HOTP counter must be non-negative")
    msg = struct.pack(">Q", counter)
    digest = hmac.new(secret_bytes, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return f"{binary % (10**digits):0{digits}d}"


def totp_code(
    secret_b32: str,
    *,
    now: datetime | None = None,
    period: int = TOTP_PERIOD_SECONDS,
    digits: int = TOTP_DIGITS,
) -> str:
    """Generate the current RFC 6238 TOTP code for ``secret_b32``."""
    return hotp(decode_base32_secret(secret_b32), time_step(now, period=period), digits=digits)


def verify_totp(
    secret_b32: str,
    code: str,
    *,
    now: datetime | None = None,
    skew: int = TOTP_SKEW_STEPS,
    last_used_step: int | None = None,
    period: int = TOTP_PERIOD_SECONDS,
    digits: int = TOTP_DIGITS,
) -> int | None:
    """Verify a TOTP ``code`` within ``+-skew`` time steps and return the matched step.

    Returns ``None`` if the code is malformed, does not match any step in the
    window, or matches a step at or before ``last_used_step`` (RFC 6238 § 5.2
    replay protection: a code from the same or an earlier 30-second window may
    never be accepted twice).
    """
    normalised = _SEPARATOR_RE.sub("", code)
    if len(normalised) != digits or not normalised.isascii() or not normalised.isdigit():
        return None

    secret_bytes = decode_base32_secret(secret_b32)
    current = time_step(now, period=period)
    matched: int | None = None
    for step in range(max(0, current - skew), current + skew + 1):
        expected = hotp(secret_bytes, step, digits=digits)
        if hmac.compare_digest(expected, normalised):
            matched = step

    if matched is None:
        return None
    if last_used_step is not None and matched <= last_used_step:
        return None
    return matched


def generate_recovery_codes(count: int = RECOVERY_CODE_COUNT) -> list[str]:
    """Generate ``count`` distinct one-time recovery codes formatted as ``XXXXX-XXXXX``."""
    codes: list[str] = []
    seen: set[str] = set()
    while len(codes) < count:
        raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(RECOVERY_CODE_LENGTH))
        if raw in seen:
            continue
        seen.add(raw)
        codes.append(f"{raw[:5]}-{raw[5:]}")
    return codes


def normalise_recovery_code(raw: str) -> str:
    """Strip whitespace/hyphens and fold case so typed recovery codes match cleanly."""
    return _SEPARATOR_RE.sub("", raw).upper()


def hash_recovery_code(raw: str) -> str:
    """SHA-256 hex digest of a normalised recovery code."""
    return hash_token(normalise_recovery_code(raw))

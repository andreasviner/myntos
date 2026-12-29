"""ECDSA P-256 verification for hardware-backed mobile biometric sign-in.

The Myntos iOS and Android app generates a NIST P-256 (``secp256r1``) key pair
on the device, seals the private key behind Face ID / Touch ID / Android
BiometricPrompt in platform secure storage, and registers the public key with
Myntos as a standard X.509 SubjectPublicKeyInfo (SPKI) DER blob.

Each biometric sign-in is a single-use challenge-response:

1. The app asks ``POST /api/v1/auth/biometric/challenge`` for a fresh 256-bit
   ``nonce`` bound to its ``device_key_id``.
2. The device unlocks its private key via biometrics and signs the canonical
   UTF-8 payload ``myntos-biometric-login-v1\\n{device_key_id}\\n{nonce}`` using
   ECDSA-SHA256.
3. ``POST /api/v1/auth/biometric/verify`` verifies that signature against the
   registered public key, consumes the challenge atomically, and issues a normal
   revocable :class:`~myntos.domain.identity.models.UserSession`.

Domain-separating the signed message ensures a signature produced for Myntos
biometric sign-in can never be replayed against another protocol or endpoint.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

# Canonical prefix bound into every biometric login signature. Changing this
# invalidates in-flight challenges across versions intentionally.
CHALLENGE_DOMAIN = "myntos-biometric-login-v1"

# Standard P-256 SPKI DER is 91 bytes; cap base64 input conservatively so an
# attacker cannot hand megabytes to the ASN.1 parser.
MAX_PUBLIC_KEY_B64_LENGTH = 512
MAX_SIGNATURE_B64_LENGTH = 256
_P256_RAW_SIGNATURE_BYTES = 64


@dataclass(frozen=True)
class ParsedPublicKey:
    """Validated P-256 public key in canonical SPKI DER form plus its digest."""

    spki_b64: str
    fingerprint: str


def _decode_b64_strict(value: str, *, max_length: int) -> bytes | None:
    """Decode standard or URL-safe base64, accepting omitted padding."""
    cleaned = value.strip()
    if not cleaned or len(cleaned) > max_length:
        return None
    # Accept both standard (+/) and base64url (-_) encodings; reject whitespace
    # or other unexpected characters before decoding.
    normalised = cleaned.replace("-", "+").replace("_", "/")
    pad = (-len(normalised)) % 4
    try:
        return base64.b64decode(normalised + ("=" * pad), validate=True)
    except (binascii.Error, ValueError):
        return None


def parse_p256_public_key(public_key_spki: str) -> ParsedPublicKey | None:
    """Validate an X.509 SPKI DER base64 (or PEM) NIST P-256 public key.

    Returns canonical base64 SPKI DER and its lowercase SHA-256 hex fingerprint,
    or ``None`` if the bytes are not a valid ``secp256r1`` public key.
    """
    raw = public_key_spki.strip()
    if not raw or len(raw) > MAX_PUBLIC_KEY_B64_LENGTH:
        return None

    try:
        if raw.startswith("-----BEGIN PUBLIC KEY-----"):
            loaded = serialization.load_pem_public_key(raw.encode("ascii"))
        else:
            der = _decode_b64_strict(raw, max_length=MAX_PUBLIC_KEY_B64_LENGTH)
            if der is None:
                return None
            loaded = serialization.load_der_public_key(der)
    except (ValueError, TypeError, UnicodeEncodeError, UnsupportedAlgorithm):
        return None

    if not isinstance(loaded, ec.EllipticCurvePublicKey):
        return None
    if not isinstance(loaded.curve, ec.SECP256R1):
        return None

    canonical_der = loaded.public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return ParsedPublicKey(
        spki_b64=base64.b64encode(canonical_der).decode("ascii"),
        fingerprint=hashlib.sha256(canonical_der).hexdigest(),
    )


def canonical_challenge_message(*, device_key_id: str, nonce: str) -> bytes:
    """Build the exact byte sequence signed by the mobile device."""
    return f"{CHALLENGE_DOMAIN}\n{device_key_id}\n{nonce}".encode()


def p1363_ecdsa_to_der(raw_sig: bytes) -> bytes | None:
    """Convert a 64-byte IEEE P1363 (r || s) P-256 signature to ASN.1 DER."""
    if len(raw_sig) != _P256_RAW_SIGNATURE_BYTES:
        return None
    r = int.from_bytes(raw_sig[:32], "big")
    s = int.from_bytes(raw_sig[32:], "big")
    if r == 0 or s == 0:
        return None
    return encode_dss_signature(r, s)


def verify_p256_signature(
    public_key_spki: str,
    *,
    device_key_id: str,
    nonce: str,
    signature_b64: str,
) -> bool:
    """Verify an ECDSA-SHA256 signature over the canonical biometric challenge.

    Accepts both ASN.1 DER (iOS Secure Enclave / Android Keystore / OpenSSL) and
    64-byte IEEE P1363 ``r || s`` (WebCrypto / ``@noble/curves``) encodings,
    trying DER first so a raw 64-byte signature whose first byte is ``0x30`` is
    never misclassified (SEC-44). Returns ``False`` on any failure; never raises.
    """
    der_key = _decode_b64_strict(public_key_spki, max_length=MAX_PUBLIC_KEY_B64_LENGTH)
    raw_sig = _decode_b64_strict(signature_b64, max_length=MAX_SIGNATURE_B64_LENGTH)
    if der_key is None or not raw_sig:
        return False

    try:
        key = serialization.load_der_public_key(der_key)
    except (ValueError, TypeError, UnsupportedAlgorithm):
        return False
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        return False

    message = canonical_challenge_message(device_key_id=device_key_id, nonce=nonce)
    try:
        key.verify(raw_sig, message, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError):
        pass

    p1363_der = p1363_ecdsa_to_der(raw_sig)
    if p1363_der is None:
        return False
    try:
        key.verify(p1363_der, message, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError):
        return False

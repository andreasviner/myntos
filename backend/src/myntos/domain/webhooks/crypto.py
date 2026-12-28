"""Fernet secret sealing, legacy fallback decryption, re-encryption, and HMAC signing for webhooks.

Extracted from :mod:`myntos.domain.webhooks.service` so webhook encryption,
key-rotation migration, and signature helpers stay cohesive and easy to audit.

When ``WEBHOOK_ENCRYPTION_KEY`` is later enabled on an installation that
previously sealed secrets with ``TOTP_ENCRYPTION_KEY`` or
``GOVERNMENT_TOKEN_KEY`` (or holds legacy plaintext ``whsec_...`` rows),
:func:`open_secret` falls back gracefully instead of failing closed, and
:func:`reencrypt_webhook_secrets` migrates every stored secret onto the
current primary Fernet key.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from dataclasses import dataclass

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.idporten.vault import derive_domain_fernet_key
from myntos.core.config import Settings, get_settings
from myntos.domain.webhooks.errors import WebhookNotAvailableError
from myntos.domain.webhooks.models import WebhookEndpoint

logger = logging.getLogger(__name__)

WEBHOOK_SECRET_PREFIX = "whsec_"  # noqa: S105 - public format prefix, not a credential
_WEBHOOK_FALLBACK_KDF_INFO = b"myntos-webhook-secret-fernet-v1"
_MIN_PLAINTEXT_SECRET_LEN = len(WEBHOOK_SECRET_PREFIX) + 8


@dataclass
class WebhookReencryptSummary:
    """Zero-secret summary of a :func:`reencrypt_webhook_secrets` pass."""

    scanned: int = 0
    already_current: int = 0
    reencrypted: int = 0


def _append_fernet(chain: list[Fernet], seen: set[bytes], key_bytes: bytes) -> None:
    if key_bytes in seen:
        return
    chain.append(Fernet(key_bytes))
    seen.add(key_bytes)


def _build_fernet_chain(settings: Settings | None = None) -> tuple[Fernet, MultiFernet, int]:
    """Return ``(primary_fernet, multi_fernet, key_count)`` covering current and fallback keys.

    The primary encryptor is ``WEBHOOK_ENCRYPTION_KEY`` when configured, else
    the HKDF-derived subkey of ``TOTP_ENCRYPTION_KEY``, else the HKDF-derived
    subkey of ``GOVERNMENT_TOKEN_KEY``. Every configured fallback key (both its
    HKDF-derived subkey and raw Fernet key) stays in ``multi_fernet`` for
    decryption so enabling a dedicated ``WEBHOOK_ENCRYPTION_KEY`` on an
    existing installation never strands previously sealed webhook secrets.
    """
    cfg = settings or get_settings()
    dedicated = cfg.webhook_encryption_key.strip()
    totp = cfg.totp_encryption_key.strip()
    gov = cfg.government_token_key.strip()

    if not (dedicated or totp or gov):
        raise WebhookNotAvailableError(
            "utgående webhooks er ikke slått på i denne installasjonen "
            "(WEBHOOK_ENCRYPTION_KEY mangler)"
        )

    chain: list[Fernet] = []
    seen: set[bytes] = set()

    if dedicated:
        try:
            _append_fernet(chain, seen, dedicated.encode("ascii"))
        except (ValueError, TypeError, UnicodeEncodeError) as error:
            raise WebhookNotAvailableError(
                "krypteringsnøkkelen for webhooks er feilkonfigurert i denne installasjonen"
            ) from error

    for label, candidate in (("TOTP_ENCRYPTION_KEY", totp), ("GOVERNMENT_TOKEN_KEY", gov)):
        if not candidate:
            continue
        is_primary = not chain
        try:
            raw = candidate.encode("ascii")
            derived = derive_domain_fernet_key(raw, info=_WEBHOOK_FALLBACK_KDF_INFO)
            _append_fernet(chain, seen, derived)
            _append_fernet(chain, seen, raw)
        except (ValueError, TypeError, UnicodeEncodeError) as error:
            if is_primary:
                raise WebhookNotAvailableError(
                    "krypteringsnøkkelen for webhooks er feilkonfigurert i denne installasjonen"
                ) from error
            logger.warning(
                "Ignoring malformed fallback webhook key from %s while dedicated key is active",
                label,
            )

    return chain[0], MultiFernet(chain), len(chain)


def _cipher(settings: Settings | None = None) -> Fernet | MultiFernet:
    primary, multi, key_count = _build_fernet_chain(settings)
    if key_count == 1:
        return primary
    return multi


def _decode_legacy_plaintext_secret(blob: bytes) -> str | None:
    """Recognize a legacy unencrypted ``whsec_...`` secret without accepting arbitrary garbage."""
    prefix_bytes = WEBHOOK_SECRET_PREFIX.encode("ascii")
    if not blob.startswith(prefix_bytes) or len(blob) < _MIN_PLAINTEXT_SECRET_LEN:
        return None
    try:
        decoded = blob.decode("ascii")
    except UnicodeDecodeError:
        return None
    if not all(0x21 <= ord(ch) <= 0x7E for ch in decoded):
        return None
    return decoded


def is_webhooks_configured(settings: Settings | None = None) -> bool:
    """Whether a valid Fernet key is available to seal webhook signing secrets."""
    try:
        _build_fernet_chain(settings)
    except WebhookNotAvailableError:
        return False
    return True


def generate_signing_secret() -> str:
    """Generate a fresh 256-bit webhook signing secret prefixed with ``whsec_``."""
    return f"{WEBHOOK_SECRET_PREFIX}{secrets.token_urlsafe(32)}"


def seal_secret(raw_secret: str, *, settings: Settings | None = None) -> bytes:
    """Encrypt a plaintext signing secret for storage in ``webhook_endpoint``."""
    primary, _, _ = _build_fernet_chain(settings)
    return primary.encrypt(raw_secret.encode("utf-8"))


def open_secret(blob: bytes, *, settings: Settings | None = None) -> str:
    """Decrypt a stored signing secret, with safe fallback for legacy plaintext or fallback keys.

    Tries the current primary Fernet key and all configured fallback keys
    (``TOTP_ENCRYPTION_KEY``, ``GOVERNMENT_TOKEN_KEY``). If Fernet decryption
    fails with :class:`InvalidToken`, accepts a legacy unencrypted
    ``whsec_...`` secret so enabling ``WEBHOOK_ENCRYPTION_KEY`` on an existing
    installation does not crash live deliveries before
    :func:`reencrypt_webhook_secrets` runs. Tampered ciphertexts or unknown
    Fernet keys still fail closed with :class:`WebhookNotAvailableError`.
    """
    _, multi, _ = _build_fernet_chain(settings)
    try:
        return multi.decrypt(blob).decode("utf-8")
    except InvalidToken as error:
        legacy = _decode_legacy_plaintext_secret(blob)
        if legacy is not None:
            logger.warning(
                "Read legacy plaintext webhook signing secret; run reencrypt_webhook_secrets()"
            )
            return legacy
        raise WebhookNotAvailableError(
            "kunne ikke dekryptere signeringshemmeligheten for webhook-endepunktet. "
            "Roter hemmeligheten eller kontakt den som drifter installasjonen"
        ) from error
    except UnicodeDecodeError as error:
        raise WebhookNotAvailableError(
            "kunne ikke dekryptere signeringshemmeligheten for webhook-endepunktet. "
            "Roter hemmeligheten eller kontakt den som drifter installasjonen"
        ) from error


async def reencrypt_webhook_secrets(
    db: AsyncSession,
    *,
    settings: Settings | None = None,
    apply: bool = True,
) -> WebhookReencryptSummary:
    """Re-seal legacy plaintext or fallback-key webhook secrets under the current primary key."""
    primary, _, _ = _build_fernet_chain(settings)
    summary = WebhookReencryptSummary()
    endpoints = list(await db.scalars(select(WebhookEndpoint).order_by(WebhookEndpoint.id)))
    for endpoint in endpoints:
        summary.scanned += 1
        try:
            primary.decrypt(endpoint.secret_encrypted)
            summary.already_current += 1
            continue
        except InvalidToken:
            pass
        plaintext = open_secret(endpoint.secret_encrypted, settings=settings)
        sealed = primary.encrypt(plaintext.encode("utf-8"))
        if apply:
            endpoint.secret_encrypted = sealed
        summary.reencrypted += 1
    if apply and summary.reencrypted:
        await db.flush()
    return summary


def compute_signature(secret: str, timestamp: int, body: str | bytes) -> str:
    """Compute ``sha256=<hex HMAC-SHA256>`` over ``"{timestamp}.{body}"``."""
    body_text = body.decode("utf-8") if isinstance(body, bytes) else body
    signed_payload = f"{timestamp}.{body_text}".encode()
    digest = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_signature(secret: str, timestamp: int, body: str | bytes, signature: str) -> bool:
    """Constant-time verification of an ``X-Myntos-Signature`` header value."""
    expected = compute_signature(secret, timestamp, body)
    return hmac.compare_digest(expected.encode("utf-8"), signature.encode("utf-8"))

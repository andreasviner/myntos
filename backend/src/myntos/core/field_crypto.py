"""Transparent AES-256-GCM field-level encryption for sensitive database text columns.

Protects sensitive non-indexed fields in PostgreSQL (employee salary bank
accounts, residential addresses, sick-leave/NAV absence notes, and full
statutory tax/MVA/annual-accounts/shareholder XML payloads) against database
dumps and backup leaks, without breaking SQL ``SUM()`` / ``GROUP BY`` ledger
queries.

Wire format stored in ``TEXT`` columns:
    ``myntos:enc:v1:<urlsafe-base64(kid_8b || nonce_12b || ciphertext || tag_16b)>``

Properties:
- **Column-bound AAD:** each :class:`EncryptedText` column binds its table and
  column name (for example ``employee.bank_account``) into the GCM AAD so
  ciphertext cannot be copied across columns.
- **Zero-downtime migration:** existing plaintext rows without the
  ``myntos:enc:v1:`` prefix read back cleanly and are encrypted automatically on
  the next update (or in bulk via ``python -m myntos.core.reencrypt_data``).
- **Fail-closed on encrypted rows:** a value starting with ``myntos:enc:v1:``
  raises :class:`FieldDecryptionError` if no matching key is configured or
  authentication fails. Ciphertext is never silently returned as plaintext.
- **Key resolution & rotation:** uses ``DATA_ENCRYPTION_KEY`` when set, falling
  back via HKDF-SHA256 domain separation to ``STORAGE_ENCRYPTION_KEY``,
  ``PAYROLL_PII_ENCRYPTION_KEY``, or ``GOVERNMENT_TOKEN_KEY``. Move retired
  keys to ``DATA_ENCRYPTION_LEGACY_KEYS`` (comma-separated) during rotation.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import Text, TypeDecorator
from sqlalchemy.engine import Dialect

from myntos.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

FIELD_ENC_PREFIX = "myntos:enc:v1:"
# Sentinel used exclusively when field encryption is unconfigured so a literal
# plaintext value starting with ``FIELD_ENC_PREFIX`` (or this escape prefix)
# round-trips losslessly without poisoning subsequent reads into permanent
# ``FieldDecryptionError`` 500s, and still re-encrypts cleanly once a key is set.
FIELD_PLAIN_PREFIX = "myntos:plain:v1:"
_KID_LEN = 8
_NONCE_LEN = 12
_TAG_LEN = 16

_PRIMARY_KDF_INFO = b"myntos-field-crypto-v1"
_FALLBACK_STORAGE_KDF_INFO = b"myntos-field-crypto-storage-v1"
_FALLBACK_PAYROLL_KDF_INFO = b"myntos-field-crypto-payroll-v1"
_FALLBACK_GOV_KDF_INFO = b"myntos-field-crypto-gov-v1"
_KID_DOMAIN = b"myntos-field-kid-v1"


class FieldEncryptionError(RuntimeError):
    """Base error for database field-level encryption configuration or decryption."""


class FieldDecryptionError(FieldEncryptionError):
    """An encrypted database field could not be authenticated or decrypted."""


@dataclass(frozen=True)
class _FieldKey:
    key: bytes
    kid: bytes


def _derive_key(raw_b64: str, *, info: bytes, setting_name: str) -> _FieldKey:
    cleaned = raw_b64.strip()
    try:
        raw_bytes = cleaned.encode("ascii")
        Fernet(raw_bytes)
        secret = base64.urlsafe_b64decode(raw_bytes)
    except (ValueError, TypeError, UnicodeEncodeError) as err:
        raise FieldEncryptionError(
            f"{setting_name} er ikke en gyldig 32-byte urlsafe-base64 nøkkel"
        ) from err
    derived = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=info,
    ).derive(secret)
    kid = hashlib.sha256(derived + _KID_DOMAIN).digest()[:_KID_LEN]
    return _FieldKey(key=derived, kid=kid)


class FieldCipher:
    """AES-256-GCM keyring for encrypting individual database text values."""

    def __init__(self, primary: _FieldKey, *, legacy: tuple[_FieldKey, ...] = ()) -> None:
        self._primary = primary
        seen: set[bytes] = {primary.kid}
        ordered = [primary]
        for entry in legacy:
            if entry.kid not in seen:
                seen.add(entry.kid)
                ordered.append(entry)
        self._keys: tuple[_FieldKey, ...] = tuple(ordered)

    @property
    def primary_kid(self) -> bytes:
        return self._primary.kid

    def encrypt(self, plaintext: str, *, aad: str) -> str:
        nonce = os.urandom(_NONCE_LEN)
        aad_bytes = (FIELD_ENC_PREFIX + aad).encode("utf-8")
        ct = AESGCM(self._primary.key).encrypt(nonce, plaintext.encode("utf-8"), aad_bytes)
        token = base64.urlsafe_b64encode(self._primary.kid + nonce + ct).decode("ascii")
        return FIELD_ENC_PREFIX + token

    def decrypt(self, stored: str, *, aad: str) -> str:
        if stored.startswith(FIELD_PLAIN_PREFIX):
            return stored[len(FIELD_PLAIN_PREFIX) :]
        if not stored.startswith(FIELD_ENC_PREFIX):
            return stored
        payload_b64 = stored[len(FIELD_ENC_PREFIX) :]
        try:
            raw = base64.urlsafe_b64decode(payload_b64.encode("ascii"))
        except (ValueError, UnicodeEncodeError) as err:
            raise FieldDecryptionError("kryptert databasefelt har ugyldig base64") from err
        if len(raw) < _KID_LEN + _NONCE_LEN + _TAG_LEN:
            raise FieldDecryptionError("kryptert databasefelt er avkortet")
        kid = raw[:_KID_LEN]
        nonce = raw[_KID_LEN : _KID_LEN + _NONCE_LEN]
        ciphertext = raw[_KID_LEN + _NONCE_LEN :]
        aad_bytes = (FIELD_ENC_PREFIX + aad).encode("utf-8")

        candidates = [k for k in self._keys if k.kid == kid] + [
            k for k in self._keys if k.kid != kid
        ]
        for entry in candidates:
            try:
                plain = AESGCM(entry.key).decrypt(nonce, ciphertext, aad_bytes)
                return plain.decode("utf-8")
            except (InvalidTag, UnicodeDecodeError):
                continue
        raise FieldDecryptionError(
            "kunne ikke dekryptere databasefeltet (feil nøkkel eller endret innhold)"
        )

    def needs_reencrypt(self, stored: str | None) -> bool:
        if stored is None:
            return False
        if not stored.startswith(FIELD_ENC_PREFIX):
            return True
        try:
            raw = base64.urlsafe_b64decode(stored[len(FIELD_ENC_PREFIX) :].encode("ascii"))
        except (ValueError, UnicodeEncodeError):
            return True
        return raw[:_KID_LEN] != self._primary.kid


_ALL_LEGACY_KDF_INFOS: tuple[bytes, ...] = (
    _PRIMARY_KDF_INFO,
    _FALLBACK_STORAGE_KDF_INFO,
    _FALLBACK_PAYROLL_KDF_INFO,
    _FALLBACK_GOV_KDF_INFO,
)
_STORAGE_LEGACY_KDF_INFOS: tuple[bytes, ...] = (
    _FALLBACK_STORAGE_KDF_INFO,
    _FALLBACK_GOV_KDF_INFO,
)


def _append_fallback_key(
    candidates: list[_FieldKey],
    raw_value: str,
    *,
    info: bytes,
    setting_name: str,
    allow_skip: bool,
) -> None:
    """Append a fallback key, failing closed only when it would be the primary key."""
    if not raw_value.strip():
        return
    try:
        candidates.append(_derive_key(raw_value, info=info, setting_name=setting_name))
    except FieldEncryptionError:
        if not allow_skip:
            raise
        logger.warning(
            "Ignoring malformed fallback field-encryption key from %s while primary key is active",
            setting_name,
        )


def resolve_field_cipher(settings: Settings | None = None) -> FieldCipher | None:
    """Resolve the active :class:`FieldCipher`, or ``None`` if no active key is configured.

    Active keys are evaluated strictly ahead of legacy rotation keys so a
    retired key in ``DATA_ENCRYPTION_LEGACY_KEYS`` or
    ``STORAGE_ENCRYPTION_LEGACY_KEYS`` can never become the primary encryptor
    when a fallback active key is configured (or when no active key is set).
    Legacy keys derive all applicable fallback HKDF domains so rows originally
    encrypted under ``GOVERNMENT_TOKEN_KEY``, ``PAYROLL_PII_ENCRYPTION_KEY``,
    or ``STORAGE_ENCRYPTION_KEY`` remain decryptable after rotation.
    """
    cfg = settings or get_settings()
    active_keys: list[_FieldKey] = []

    if cfg.data_encryption_key.strip():
        active_keys.append(
            _derive_key(
                cfg.data_encryption_key,
                info=_PRIMARY_KDF_INFO,
                setting_name="DATA_ENCRYPTION_KEY",
            )
        )
    _append_fallback_key(
        active_keys,
        cfg.storage_encryption_key,
        info=_FALLBACK_STORAGE_KDF_INFO,
        setting_name="STORAGE_ENCRYPTION_KEY",
        allow_skip=bool(active_keys),
    )
    _append_fallback_key(
        active_keys,
        cfg.payroll_pii_encryption_key,
        info=_FALLBACK_PAYROLL_KDF_INFO,
        setting_name="PAYROLL_PII_ENCRYPTION_KEY",
        allow_skip=bool(active_keys),
    )
    _append_fallback_key(
        active_keys,
        cfg.government_token_key,
        info=_FALLBACK_GOV_KDF_INFO,
        setting_name="GOVERNMENT_TOKEN_KEY",
        allow_skip=bool(active_keys),
    )

    legacy_keys: list[_FieldKey] = []
    for raw_legacy in cfg.data_encryption_legacy_keys.split(","):
        if raw_legacy.strip():
            for kdf_info in _ALL_LEGACY_KDF_INFOS:
                legacy_keys.append(
                    _derive_key(
                        raw_legacy,
                        info=kdf_info,
                        setting_name="DATA_ENCRYPTION_LEGACY_KEYS",
                    )
                )

    if not active_keys:
        if cfg.data_encryption_required:
            raise FieldEncryptionError(
                "DATA_ENCRYPTION_REQUIRED er aktivert, men ingen krypteringsnøkkel er konfigurert"
            )
        return None

    for raw_legacy_storage in cfg.storage_encryption_legacy_keys.split(","):
        if not raw_legacy_storage.strip():
            continue
        before = len(legacy_keys)
        _append_fallback_key(
            legacy_keys,
            raw_legacy_storage,
            info=_STORAGE_LEGACY_KDF_INFOS[0],
            setting_name="STORAGE_ENCRYPTION_LEGACY_KEYS",
            allow_skip=True,
        )
        if len(legacy_keys) > before:
            for extra_info in _STORAGE_LEGACY_KDF_INFOS[1:]:
                legacy_keys.append(
                    _derive_key(
                        raw_legacy_storage,
                        info=extra_info,
                        setting_name="STORAGE_ENCRYPTION_LEGACY_KEYS",
                    )
                )

    return FieldCipher(active_keys[0], legacy=tuple(active_keys[1:] + legacy_keys))


def is_field_encryption_configured(settings: Settings | None = None) -> bool:
    """Whether valid application-level database field encryption is active."""
    try:
        return resolve_field_cipher(settings) is not None
    except FieldEncryptionError:
        return False


class EncryptedText(TypeDecorator[str]):
    """SQLAlchemy ``TEXT`` column transparently encrypted with AES-256-GCM at rest."""

    impl = Text
    cache_ok = True

    def __init__(self, *, aad: str) -> None:
        super().__init__()
        self._aad = aad

    def process_bind_param(self, value: str | None, dialect: Dialect) -> str | None:
        del dialect
        if value is None:
            return None
        cipher = resolve_field_cipher()
        if cipher is None:
            if value.startswith((FIELD_ENC_PREFIX, FIELD_PLAIN_PREFIX)):
                return FIELD_PLAIN_PREFIX + value
            return value
        return cipher.encrypt(value, aad=self._aad)

    def process_result_value(self, value: str | None, dialect: Dialect) -> str | None:
        del dialect
        if value is None:
            return None
        if value.startswith(FIELD_PLAIN_PREFIX):
            return value[len(FIELD_PLAIN_PREFIX) :]
        if not value.startswith(FIELD_ENC_PREFIX):
            return value
        cipher = resolve_field_cipher()
        if cipher is None:
            raise FieldDecryptionError(
                "databasefeltet er kryptert, men ingen krypteringsnøkkel er konfigurert"
            )
        return cipher.decrypt(value, aad=self._aad)

    def copy(self, **kw: Any) -> EncryptedText:
        del kw
        return EncryptedText(aad=self._aad)

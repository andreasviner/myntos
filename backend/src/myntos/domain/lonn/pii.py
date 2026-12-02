"""Encrypted handling and validation of employee national IDs (fødselsnummer / D-nummer).

Norwegian payroll reporting (a-melding, skattekort) legally requires the employee's
11-digit fødselsnummer or D-nummer (personopplysningsloven § 12, a-opplysningsloven § 3).
To protect employees against database leaks:

- Plaintext ``fnr`` is NEVER stored in the database, NEVER logged, NEVER printed
  on payslips or Sammenstillingsoppgave PDFs, and NEVER used as a PDF password.
- Storage uses Fernet authenticated encryption under ``PAYROLL_PII_ENCRYPTION_KEY``
  (falling back to ``GOVERNMENT_TOKEN_KEY`` when unset; fail-closed HTTP 503 if
  neither is configured).
- Per-company uniqueness uses a keyed HMAC-SHA256 digest derived from the same
  Fernet secret with a dedicated domain separator, so duplicate checks work
  without indexing plaintext national IDs.
"""

from __future__ import annotations

import hashlib
import hmac
from datetime import date

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from myntos.auth.idporten.vault import derive_domain_fernet_key
from myntos.core.config import Settings, get_settings
from myntos.domain.lonn.errors import InvalidPayrollDataError, PayrollPiiNotAvailableError

_FNR_W1 = (3, 7, 6, 1, 8, 9, 4, 5, 2)
_FNR_W2 = (5, 4, 3, 2, 7, 6, 5, 4, 3, 2)
_HMAC_DOMAIN = b"myntos-payroll-fnr-hmac-v1"
_FALLBACK_KDF_INFO = b"myntos-payroll-pii-fernet-v1"


def _raw_key(settings: Settings | None = None) -> bytes:
    cfg = settings or get_settings()
    key = cfg.payroll_pii_encryption_key.strip() or cfg.government_token_key.strip()
    if not key:
        raise PayrollPiiNotAvailableError(
            "krypteringsnøkkel for lønn (PAYROLL_PII_ENCRYPTION_KEY) er ikke konfigurert i "
            "denne installasjonen"
        )
    try:
        key_bytes = key.encode("ascii")
        # Validate that the key is a genuine 32-byte urlsafe-base64 Fernet key.
        Fernet(key_bytes)
    except (ValueError, TypeError, UnicodeEncodeError) as err:
        raise PayrollPiiNotAvailableError(
            "krypteringsnøkkel for lønn (PAYROLL_PII_ENCRYPTION_KEY) er ugyldig konfigurert"
        ) from err
    return key_bytes


def _cipher(settings: Settings | None = None) -> Fernet | MultiFernet:
    cfg = settings or get_settings()
    raw = _raw_key(cfg)
    if cfg.payroll_pii_encryption_key.strip():
        return Fernet(raw)
    # Domain-separated HKDF subkey for new writes; keep legacy raw fallback for decrypting old rows.
    derived = derive_domain_fernet_key(raw, info=_FALLBACK_KDF_INFO)
    return MultiFernet([Fernet(derived), Fernet(raw)])


def is_pii_encryption_configured(settings: Settings | None = None) -> bool:
    """Whether a valid Fernet key is configured for employee national IDs."""
    try:
        _raw_key(settings)
    except PayrollPiiNotAvailableError:
        return False
    return True


def validate_fnr(raw: str) -> str:
    """Normalise and mod-11 validate a Norwegian fødselsnummer or D-nummer.

    Accepts real fødselsnumre, D-numre (day + 40), and Skatteetaten Tenor
    synthetic test numbers (month + 80), all of which obey Norwegian mod-11
    control weights.
    """
    digits = raw.replace(" ", "").replace("-", "")
    if len(digits) != 11 or not digits.isascii() or not digits.isdigit():
        raise InvalidPayrollDataError("fødselsnummer eller D-nummer må være 11 siffer")
    nums = [int(ch) for ch in digits]
    r1 = sum(a * b for a, b in zip(nums[:9], _FNR_W1, strict=True)) % 11
    k1 = 0 if r1 == 0 else 11 - r1
    if k1 == 10 or k1 != nums[9]:
        raise InvalidPayrollDataError("fødselsnummeret har feil kontrollsiffer")
    r2 = sum(a * b for a, b in zip(nums[:10], _FNR_W2, strict=True)) % 11
    k2 = 0 if r2 == 0 else 11 - r2
    if k2 == 10 or k2 != nums[10]:
        raise InvalidPayrollDataError("fødselsnummeret har feil kontrollsiffer")
    return digits


def mask_fnr(fnr: str) -> str:
    """Return ``DDMMYY *****`` so JSON responses and UI tables never expose full fnr."""
    if len(fnr) != 11:
        return "****** *****"
    return f"{fnr[:6]} *****"


def birth_date_from_fnr(fnr: str) -> date | None:
    """Best-effort birth date extraction from a validated 11-digit fnr / D-nummer.

    Handles standard century rules for individnummer (digits 7-9), D-numbers
    (day - 40), and Skatteetaten Tenor synthetic numbers (month - 80). Returns
    ``None`` if the encoded calendar date is not a valid date.
    """
    if len(fnr) != 11 or not fnr.isdigit():
        return None
    day = int(fnr[0:2])
    month = int(fnr[2:4])
    yy = int(fnr[4:6])
    individ = int(fnr[6:9])

    # D-number: day is offset by +40.
    if 41 <= day <= 71:
        day -= 40
    # Skatteetaten Tenor synthetic numbers: month is offset by +80 (or +40 in H-numbers).
    if 81 <= month <= 92:
        month -= 80
    elif 41 <= month <= 52:
        month -= 40

    if 0 <= individ <= 499:
        century = 1900
    elif 500 <= individ <= 749 and yy >= 54:
        century = 1800
    elif 500 <= individ <= 999 and yy <= 39:
        century = 2000
    elif 900 <= individ <= 999 and yy >= 40:
        century = 1900
    else:
        return None

    try:
        return date(century + yy, month, day)
    except ValueError:
        return None


def seal_fnr(fnr: str, *, settings: Settings | None = None) -> bytes:
    """Encrypt a validated 11-digit fødselsnummer for storage in ``employee.fnr_encrypted``."""
    return _cipher(settings).encrypt(fnr.encode("ascii"))


def open_fnr(blob: bytes, *, settings: Settings | None = None) -> str:
    """Decrypt a stored fødselsnummer. Raises 503 if decryption fails."""
    try:
        return _cipher(settings).decrypt(blob).decode("ascii")
    except (InvalidToken, UnicodeDecodeError) as err:
        raise PayrollPiiNotAvailableError(
            "kunne ikke dekryptere fødselsnummer. Kontroller PAYROLL_PII_ENCRYPTION_KEY."
        ) from err


def fnr_hmac(company_id: int, fnr: str, *, settings: Settings | None = None) -> str:
    """Keyed per-company HMAC-SHA256 digest for duplicate detection without plaintext indexing."""
    subkey = hashlib.sha256(_HMAC_DOMAIN + _raw_key(settings)).digest()
    msg = f"{company_id}:{fnr}".encode("ascii")
    return hmac.new(subkey, msg, hashlib.sha256).hexdigest()

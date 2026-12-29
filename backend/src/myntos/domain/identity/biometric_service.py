"""Hardware-backed mobile biometric device enrollment and challenge-response sign-in.

Everything that reads or mutates ``biometric_device`` and
``biometric_login_challenge`` lives here so the HTTP endpoints remain thin.

Key invariants:

- **No BankID accounts.** BankID merchant terms forbid ID-veksling: using a
  BankID sign-in to establish an independent credential of our own
  (docs/integrations/bankid.md). BankID accounts are refused both at enrollment
  and at verification with :class:`BankidAccountError`.
- **Single-use cryptographic challenges.** Every biometric sign-in issues a
  256-bit nonce valid for two minutes and capped at three signature attempts.
  Verification validates ECDSA-SHA256 over ``myntos-biometric-login-v1\\n
  {device_key_id}\\n{nonce}`` and consumes the challenge atomically with
  ``UPDATE ... WHERE consumed_at IS NULL``.
- **Failed verifications survive rollback.** A bad signature increments both the
  challenge attempt counter and the account's ``failed_login_attempts`` (sharing
  the normal account lockout) and commits before raising.
- **Immediate revocation.** Revoking a device on ``/konto/`` or inside the app
  stamps ``revoked_at`` and deletes its pending challenges immediately.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.biometric import parse_p256_public_key, verify_p256_signature
from myntos.auth.tokens import generate_token, hash_token
from myntos.core.clock import as_utc, utc_now
from myntos.domain.identity import service
from myntos.domain.identity.errors import (
    AccountDisabledError,
    BankidAccountError,
    BiometricDeviceLimitError,
    BiometricDeviceNotFoundError,
    InvalidBiometricChallengeError,
    InvalidBiometricDeviceError,
    InvalidBiometricKeyError,
    InvalidBiometricSignatureError,
)
from myntos.domain.identity.models import (
    BiometricDevice,
    BiometricLoginChallenge,
    BiometricPlatform,
    User,
)
from myntos.domain.identity.service.common import _clean_name, is_valid_pg_int32

# Generous enough for a phone, a work phone, and an iPad, low enough to prevent
# unbounded growth from a misbehaving client.
MAX_ACTIVE_DEVICES_PER_USER = 10
CHALLENGE_TTL = timedelta(minutes=2)
MAX_CHALLENGE_ATTEMPTS = 3


@dataclass(frozen=True)
class EnrolledBiometricDevice:
    """Newly enrolled biometric device paired with its one-time ``device_key_id``."""

    device: BiometricDevice
    device_key_id: str


@dataclass(frozen=True)
class IssuedBiometricChallenge:
    """Short-lived challenge sent to the app to be signed after Face ID / Biometrics."""

    challenge_token: str
    nonce: str
    expires_at: datetime


async def clear_challenges_for_user(db: AsyncSession, user_id: int) -> None:
    """Delete pending biometric login challenges for ``user_id``."""
    await db.execute(
        delete(BiometricLoginChallenge).where(BiometricLoginChallenge.user_id == user_id)
    )


async def revoke_all_devices(db: AsyncSession, user_id: int) -> int:
    """Revoke every active biometric device for ``user_id`` and clear challenges.

    Locks ``app_user`` ``FOR UPDATE`` first (canonical ``User -> BiometricDevice
    -> BiometricLoginChallenge`` lock order) so bulk revocation serializes cleanly
    against concurrent enrollment, challenge issuance, and signature verification.
    """
    now = utc_now()
    await db.scalar(select(User.id).where(User.id == user_id).with_for_update())
    result = await db.execute(
        update(BiometricDevice)
        .where(BiometricDevice.user_id == user_id, BiometricDevice.revoked_at.is_(None))
        .values(revoked_at=now)
        .execution_options(synchronize_session="fetch")
    )
    await clear_challenges_for_user(db, user_id)
    return int(getattr(result, "rowcount", 0) or 0)


async def list_active_devices(db: AsyncSession, user_id: int) -> list[BiometricDevice]:
    """Return every active biometric device enrolled on ``user_id``, newest activity first."""
    rows = await db.scalars(
        select(BiometricDevice)
        .where(BiometricDevice.user_id == user_id, BiometricDevice.revoked_at.is_(None))
        .order_by(
            BiometricDevice.last_used_at.desc().nullslast(),
            BiometricDevice.created_at.desc(),
            BiometricDevice.id.desc(),
        )
    )
    return list(rows)


async def enroll_device(
    db: AsyncSession,
    user: User,
    *,
    device_name: str,
    platform: BiometricPlatform,
    public_key_spki: str,
) -> EnrolledBiometricDevice:
    """Register a mobile device's P-256 public key for biometric sign-in."""
    # Serialize enrollment against concurrent device enrollments (10-device cap),
    # concurrent BankID account switches, and account deactivation/erasure.
    locked_user = await db.scalar(
        select(User)
        .where(User.id == user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_user is None or not locked_user.is_active or locked_user.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    if await service.is_bankid_account(db, locked_user.id):
        raise BankidAccountError(
            "kontoen logger inn med BankID og kan ikke sette opp biometrisk nøkkel her. "
            "BankID er den eneste måten inn på kontoen."
        )

    parsed = parse_p256_public_key(public_key_spki)
    if parsed is None:
        raise InvalidBiometricKeyError(
            "ugyldig offentlig nøkkel: forventet en NIST P-256 (SPKI) nøkkel"
        )

    cleaned_name = (_clean_name(device_name) or "")[:120]
    if not cleaned_name:
        cleaned_name = "iPhone eller iPad" if platform == BiometricPlatform.IOS else "Android-enhet"

    active_count = await db.scalar(
        select(func.count())
        .select_from(BiometricDevice)
        .where(BiometricDevice.user_id == user.id, BiometricDevice.revoked_at.is_(None))
    )
    if int(active_count or 0) >= MAX_ACTIVE_DEVICES_PER_USER:
        raise BiometricDeviceLimitError(
            f"du kan ha opptil {MAX_ACTIVE_DEVICES_PER_USER} aktive mobilenheter med biometri. "
            "Fjern en gammel enhet under «Din konto» først."
        )

    device_key_id = generate_token()
    device = BiometricDevice(
        user_id=user.id,
        key_id_hash=hash_token(device_key_id),
        device_name=cleaned_name,
        platform=platform,
        public_key_spki=parsed.spki_b64,
        public_key_fingerprint=parsed.fingerprint,
        created_at=utc_now(),
    )
    db.add(device)
    await db.flush()
    return EnrolledBiometricDevice(device=device, device_key_id=device_key_id)


async def revoke_device(db: AsyncSession, *, user_id: int, device_id: int) -> None:
    """Revoke one active biometric device belonging to ``user_id``.

    Looks up ``user_id`` in the same query so naming another person's device id
    returns the same 404 as an unknown id. Acquires ``User -> BiometricDevice
    -> BiometricLoginChallenge`` in canonical lock order to prevent AB-BA
    deadlocks and TOCTOU sign-in races against concurrent verification.
    """
    await db.scalar(select(User.id).where(User.id == user_id).with_for_update())
    if not is_valid_pg_int32(device_id):
        raise BiometricDeviceNotFoundError("fant ingen slik mobilenhet")
    device = await db.scalar(
        select(BiometricDevice)
        .where(
            BiometricDevice.id == device_id,
            BiometricDevice.user_id == user_id,
            BiometricDevice.revoked_at.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if device is None:
        raise BiometricDeviceNotFoundError("fant ingen slik mobilenhet")
    device.revoked_at = utc_now()
    await db.flush()
    await db.execute(
        delete(BiometricLoginChallenge).where(BiometricLoginChallenge.device_id == device.id)
    )
    await db.flush()


async def _resolve_active_device_and_user(
    db: AsyncSession,
    *,
    device_key_id: str,
    lock_user: bool = False,
) -> tuple[BiometricDevice, User]:
    """Load an active enrolled device and validate its owner may sign in."""
    cleaned = device_key_id.strip()
    if not cleaned:
        raise InvalidBiometricDeviceError("biometrisk innlogging er ikke aktiv for denne enheten")
    device = await db.scalar(
        select(BiometricDevice)
        .where(
            BiometricDevice.key_id_hash == hash_token(cleaned),
            BiometricDevice.revoked_at.is_(None),
        )
        .execution_options(populate_existing=True)
    )
    if device is None:
        raise InvalidBiometricDeviceError("biometrisk innlogging er ikke aktiv for denne enheten")

    user_stmt = (
        select(User).where(User.id == device.user_id).execution_options(populate_existing=True)
    )
    if lock_user:
        # Lock User FOR UPDATE BEFORE mutating BiometricLoginChallenge so lock
        # order (User -> BiometricDevice -> BiometricLoginChallenge) matches
        # enrollment/revocation/BankID-switch paths and observes concurrent
        # deactivation, erasure, BankID switches, or device revocation.
        user_stmt = user_stmt.with_for_update()
    user = await db.scalar(user_stmt)
    if user is None or user.deleted_at is not None:
        raise InvalidBiometricDeviceError("biometrisk innlogging er ikke aktiv for denne enheten")
    if not user.is_active:
        raise AccountDisabledError("kontoen er deaktivert")
    if await service.is_bankid_account(db, user.id):
        raise BankidAccountError("kontoen logger inn med BankID, så logg inn med BankID")

    if lock_user:
        device = await db.scalar(
            select(BiometricDevice)
            .where(
                BiometricDevice.id == device.id,
                BiometricDevice.user_id == user.id,
                BiometricDevice.revoked_at.is_(None),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if device is None:
            raise InvalidBiometricDeviceError(
                "biometrisk innlogging er ikke aktiv for denne enheten"
            )
    # SEC-20: password lockout (``user.locked_until``) intentionally does not
    # block cryptographic P-256 biometric sign-in (matching ``auth/passkeys.py``),
    # so remote password brute-force against a victim's email cannot DoS their
    # hardware-backed device login; per-challenge attempts are still capped at 3.
    return device, user


async def issue_login_challenge(
    db: AsyncSession, *, device_key_id: str
) -> IssuedBiometricChallenge:
    """Mint a fresh two-minute single-use challenge for an enrolled mobile device."""
    device, user = await _resolve_active_device_and_user(
        db, device_key_id=device_key_id, lock_user=True
    )
    now = utc_now()
    # Clean up expired challenges for this device while issuing a fresh one.
    await db.execute(
        delete(BiometricLoginChallenge)
        .where(
            BiometricLoginChallenge.device_id == device.id,
            BiometricLoginChallenge.expires_at <= now,
        )
        .execution_options(synchronize_session=False)
    )
    challenge_token = generate_token()
    nonce = generate_token()
    expires_at = now + CHALLENGE_TTL
    db.add(
        BiometricLoginChallenge(
            device_id=device.id,
            user_id=user.id,
            token_hash=hash_token(challenge_token),
            nonce=nonce,
            attempts=0,
            created_at=now,
            expires_at=expires_at,
        )
    )
    await db.flush()
    return IssuedBiometricChallenge(
        challenge_token=challenge_token,
        nonce=nonce,
        expires_at=expires_at,
    )


async def verify_login_challenge(
    db: AsyncSession,
    *,
    device_key_id: str,
    challenge_token: str,
    signature: str,
) -> User:
    """Verify the device's ECDSA-SHA256 signature and consume the challenge atomically."""
    cleaned_device_key = device_key_id.strip()
    device, user = await _resolve_active_device_and_user(
        db, device_key_id=cleaned_device_key, lock_user=True
    )
    now = utc_now()

    challenge = await db.scalar(
        select(BiometricLoginChallenge)
        .where(
            BiometricLoginChallenge.token_hash == hash_token(challenge_token.strip()),
            BiometricLoginChallenge.device_id == device.id,
        )
        .execution_options(populate_existing=True)
    )
    if (
        challenge is None
        or challenge.consumed_at is not None
        or as_utc(challenge.expires_at) <= now
        or challenge.attempts >= MAX_CHALLENGE_ATTEMPTS
    ):
        raise InvalidBiometricChallengeError(
            "innloggingsutfordringen har utløpt eller er allerede brukt. Prøv igjen."
        )

    # Atomically reserve an attempt slot before signature verification (SEC-07).
    claimed_attempts = await db.scalar(
        update(BiometricLoginChallenge)
        .where(
            BiometricLoginChallenge.id == challenge.id,
            BiometricLoginChallenge.consumed_at.is_(None),
            BiometricLoginChallenge.expires_at > now,
            BiometricLoginChallenge.attempts < MAX_CHALLENGE_ATTEMPTS,
        )
        .values(attempts=BiometricLoginChallenge.attempts + 1)
        .returning(BiometricLoginChallenge.attempts)
        .execution_options(synchronize_session="fetch")
    )
    if claimed_attempts is None:
        raise InvalidBiometricChallengeError(
            "innloggingsutfordringen har utløpt eller er allerede brukt. Prøv igjen."
        )

    valid = verify_p256_signature(
        device.public_key_spki,
        device_key_id=cleaned_device_key,
        nonce=challenge.nonce,
        signature_b64=signature,
    )
    if not valid:
        if int(claimed_attempts) >= MAX_CHALLENGE_ATTEMPTS:
            await db.execute(
                update(BiometricLoginChallenge)
                .where(
                    BiometricLoginChallenge.id == challenge.id,
                    BiometricLoginChallenge.consumed_at.is_(None),
                )
                .values(consumed_at=now)
            )
        await service.record_failed_login(db, user)
        # Commit failed attempt + lockout state before raising so rollback does not erase it.
        await db.commit()
        raise InvalidBiometricSignatureError("kunne ikke bekrefte biometrisk signatur")

    # Atomically consume the challenge so concurrent replays can never both succeed.
    consumed = await db.execute(
        update(BiometricLoginChallenge)
        .where(
            BiometricLoginChallenge.id == challenge.id,
            BiometricLoginChallenge.consumed_at.is_(None),
            BiometricLoginChallenge.expires_at > now,
        )
        .values(consumed_at=now)
        .execution_options(synchronize_session=False)
    )
    if int(getattr(consumed, "rowcount", 0) or 0) != 1:
        raise InvalidBiometricChallengeError(
            "innloggingsutfordringen har utløpt eller er allerede brukt. Prøv igjen."
        )

    device.last_used_at = now
    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login_at = now
    await db.flush()
    return user

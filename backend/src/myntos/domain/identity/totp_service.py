"""Two-factor authentication (TOTP + recovery codes) domain operations.

Everything that reads or mutates ``user_totp``, ``user_recovery_code``, and
``totp_login_challenge`` lives here so the API layer only translates HTTP to
domain calls.

Key invariants:

- **Password accounts only.** BankID accounts sign in with BankID alone
  (docs/integrations/bankid.md) and are refused with :class:`BankidAccountError`.
  Google/Microsoft-only accounts without a password rely on their provider's
  2FA and are refused with :class:`NoPasswordSetError`.
- **Fail closed when unconfigured.** Without ``TOTP_ENCRYPTION_KEY``, setup is
  refused with :class:`TotpNotAvailableError` (503) rather than storing seeds
  in plaintext; verification likewise fails closed if decryption fails.
- **Confirm identity on every change.** Starting setup, regenerating recovery
  codes, and disabling 2FA all require confirming the current password through
  :func:`myntos.domain.identity.service.confirm_identity`, sharing the account
  lockout.
- **Atomic replay and single-use guarantees.** Accepting a TOTP code advances
  ``last_used_step`` with a conditional ``UPDATE``; redeeming a recovery code
  or a login challenge uses ``UPDATE ... WHERE consumed_at IS NULL``.
- **Failed attempts survive rollback.** Wrong codes during login or setup
  confirmation increment the challenge attempt counter and the account's
  ``failed_login_attempts`` and commit before raising.
"""

from __future__ import annotations

import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.tokens import generate_token, hash_token
from myntos.auth.totp import (
    TOTP_DIGITS,
    TOTP_ISSUER,
    TOTP_PERIOD_SECONDS,
    build_otpauth_uri,
    generate_recovery_codes,
    generate_totp_secret,
    hash_recovery_code,
    is_totp_configured,
    open_secret,
    seal_secret,
    verify_totp,
)
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.domain.identity import service
from myntos.domain.identity.errors import (
    AccountDisabledError,
    AccountLockedError,
    BankidAccountError,
    InvalidTotpChallengeError,
    InvalidTotpCodeError,
    NoPasswordSetError,
    TotpAlreadyEnabledError,
    TotpConfirmationFailedError,
    TotpNotAvailableError,
    TotpNotEnabledError,
    TotpNotPendingError,
)
from myntos.domain.identity.models import (
    TotpLoginChallenge,
    User,
    UserRecoveryCode,
    UserSession,
    UserTotp,
)


@dataclass(frozen=True)
class TotpStatus:
    """Current 2FA state for one signed-in account."""

    available: bool
    enabled: bool
    pending: bool
    confirmed_at: datetime | None
    recovery_codes_remaining: int
    can_enable: bool


@dataclass(frozen=True)
class TotpSetup:
    """Freshly generated unconfirmed TOTP seed returned once to the user."""

    secret: str
    otpauth_uri: str
    issuer: str
    account_name: str
    digits: int
    period: int


@dataclass(frozen=True)
class IssuedTotpChallenge:
    """Opaque step-2 login challenge handed back after password verification."""

    token: str
    expires_at: datetime


@dataclass(frozen=True)
class IssuedEmailOtpChallenge:
    """Opaque step-2 login challenge paired with a 6-digit emailed one-time code."""

    token: str
    code: str
    expires_at: datetime


@dataclass(frozen=True)
class VerifiedTotpLogin:
    """Outcome of a successful step-2 TOTP, recovery-code, or email-OTP login."""

    user: User
    issue_bearer_token: bool
    used_recovery_code: bool
    method: Literal["totp", "email"] = "totp"


def _hash_email_otp(challenge_token: str, digits: str) -> str:
    """Bind a 6-digit email OTP to its 256-bit challenge token before hashing.

    Salting with the opaque challenge token (which is never stored in plaintext)
    prevents offline brute-forcing of the 10^6 code space from a database dump.
    """
    return hash_token(f"email-otp:{challenge_token}:{digits}")


async def has_confirmed_totp(db: AsyncSession, user_id: int) -> bool:
    """Whether ``user_id`` has active (confirmed) two-factor authentication."""
    found = await db.scalar(
        select(UserTotp.id).where(UserTotp.user_id == user_id, UserTotp.confirmed_at.is_not(None))
    )
    return found is not None


async def clear_totp_for_user(db: AsyncSession, user_id: int) -> None:
    """Delete TOTP enrollment, recovery codes, and login challenges for ``user_id``."""
    await db.execute(delete(TotpLoginChallenge).where(TotpLoginChallenge.user_id == user_id))
    await db.execute(delete(UserRecoveryCode).where(UserRecoveryCode.user_id == user_id))
    await db.execute(delete(UserTotp).where(UserTotp.user_id == user_id))


async def _get_user_totp(db: AsyncSession, user_id: int) -> UserTotp | None:
    row: UserTotp | None = await db.scalar(
        select(UserTotp)
        .where(UserTotp.user_id == user_id)
        .execution_options(populate_existing=True)
    )
    return row


async def _lock_user(db: AsyncSession, user_id: int) -> User:
    """Serialize concurrent 2FA mutations on one account and verify it is still live."""
    locked: User | None = await db.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None or not locked.is_active or locked.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    return locked


async def _replace_recovery_codes(db: AsyncSession, user_id: int) -> list[str]:
    """Delete any old recovery codes and store 8 freshly hashed replacements."""
    await db.execute(delete(UserRecoveryCode).where(UserRecoveryCode.user_id == user_id))
    plaintext_codes = generate_recovery_codes()
    now = utc_now()
    for code in plaintext_codes:
        db.add(
            UserRecoveryCode(
                user_id=user_id,
                code_hash=hash_recovery_code(code),
                created_at=now,
            )
        )
    await db.flush()
    return plaintext_codes


async def _require_password_account(db: AsyncSession, user: User) -> None:
    """Refuse BankID accounts and passwordless provider accounts."""
    if await service.is_bankid_account(db, user.id):
        raise BankidAccountError(
            "kontoen logger inn med BankID og bruker ikke tofaktorautentisering her. "
            "BankID er allerede den eneste måten inn på kontoen."
        )
    if not user.has_password:
        raise NoPasswordSetError(
            "tofaktorautentisering gjelder bare kontoer med passord. Kontoer som bare logger inn "
            "med Google eller Microsoft bruker tofaktorautentisering hos leverandøren."
        )


async def get_status(db: AsyncSession, user: User) -> TotpStatus:
    """Report whether 2FA is available, enabled, and how many recovery codes remain."""
    available = is_totp_configured()
    bankid = await service.is_bankid_account(db, user.id)
    row = await _get_user_totp(db, user.id)
    enabled = row is not None and row.confirmed_at is not None
    pending = row is not None and row.confirmed_at is None
    remaining = 0
    if enabled:
        count = await db.scalar(
            select(func.count())
            .select_from(UserRecoveryCode)
            .where(UserRecoveryCode.user_id == user.id, UserRecoveryCode.consumed_at.is_(None))
        )
        remaining = int(count or 0)
    return TotpStatus(
        available=available,
        enabled=enabled,
        pending=pending,
        confirmed_at=as_utc(row.confirmed_at) if row is not None and row.confirmed_at else None,
        recovery_codes_remaining=remaining,
        can_enable=available and user.has_password and not bankid and not enabled,
    )


async def begin_setup(
    db: AsyncSession,
    user: User,
    *,
    password: str | None,
    session: UserSession,
    require_verified_email: bool = False,
) -> TotpSetup:
    """Generate and store an unconfirmed encrypted TOTP secret after confirming password."""
    await _require_password_account(db, user)
    if not is_totp_configured():
        raise TotpNotAvailableError("tofaktorautentisering er ikke slått på i denne installasjonen")

    existing = await _get_user_totp(db, user.id)
    if existing is not None and existing.confirmed_at is not None:
        raise TotpAlreadyEnabledError("tofaktorautentisering er allerede slått på for kontoen")

    await service.confirm_identity(
        db,
        user,
        password=password,
        session=session,
        action="sette opp tofaktorautentisering",
    )

    if require_verified_email and user.email_verified_at is None:
        from myntos.domain.identity.errors import EmailVerificationRequiredError

        raise EmailVerificationRequiredError(
            "bekreft e-postadressen din først (lenken i e-posten fra Myntos) før du slår på "
            "tofaktorautentisering"
        )

    # Serialize after Argon2 password verification and re-check account/TOTP
    # state so a concurrent confirm_setup, BankID switch, or account erasure
    # cannot be overwritten by a stale pre-Argon2 read.
    locked_user = await _lock_user(db, user.id)
    await _require_password_account(db, locked_user)
    if require_verified_email and locked_user.email_verified_at is None:
        from myntos.domain.identity.errors import EmailVerificationRequiredError

        raise EmailVerificationRequiredError(
            "bekreft e-postadressen din først (lenken i e-posten fra Myntos) før du slår på "
            "tofaktorautentisering"
        )
    fresh = await _get_user_totp(db, locked_user.id)
    if fresh is not None and fresh.confirmed_at is not None:
        raise TotpAlreadyEnabledError("tofaktorautentisering er allerede slått på for kontoen")

    # Replace only unconfirmed setups; never delete a confirmed row.
    await db.execute(
        delete(UserTotp)
        .where(UserTotp.user_id == locked_user.id, UserTotp.confirmed_at.is_(None))
        .execution_options(synchronize_session="fetch")
    )

    secret = generate_totp_secret()
    try:
        async with db.begin_nested():
            db.add(
                UserTotp(
                    user_id=locked_user.id,
                    secret_encrypted=seal_secret(secret),
                    confirmed_at=None,
                    last_used_step=None,
                    created_at=utc_now(),
                )
            )
            await db.flush()
    except IntegrityError as error:
        current = await _get_user_totp(db, locked_user.id)
        if current is not None and current.confirmed_at is not None:
            raise TotpAlreadyEnabledError(
                "tofaktorautentisering er allerede slått på for kontoen"
            ) from error
        raise

    return TotpSetup(
        secret=secret,
        otpauth_uri=build_otpauth_uri(email=locked_user.email, secret=secret),
        issuer=TOTP_ISSUER,
        account_name=locked_user.email,
        digits=TOTP_DIGITS,
        period=TOTP_PERIOD_SECONDS,
    )


async def confirm_setup(db: AsyncSession, user: User, *, code: str) -> list[str]:
    """Verify the first 6-digit code, activate TOTP, and issue 8 recovery codes once."""
    await _require_password_account(db, user)
    if not is_totp_configured():
        raise TotpNotAvailableError("tofaktorautentisering er ikke slått på i denne installasjonen")

    now = utc_now()
    locked_user = await _lock_user(db, user.id)
    await _require_password_account(db, locked_user)
    if locked_user.locked_until is not None and as_utc(locked_user.locked_until) > now:
        raise AccountLockedError("kontoen er midlertidig låst etter for mange forsøk")

    row = await _get_user_totp(db, locked_user.id)
    if row is None:
        raise TotpNotPendingError("start oppsettet av tofaktorautentisering først")
    if row.confirmed_at is not None:
        raise TotpAlreadyEnabledError("tofaktorautentisering er allerede slått på for kontoen")

    secret = open_secret(row.secret_encrypted)
    matched_step = verify_totp(secret, code, now=now, last_used_step=None)
    if matched_step is None:
        await service.record_failed_login(db, locked_user)
        # Committed because the request is about to fail and its rollback would
        # discard the lockout counter.
        await db.commit()
        raise TotpConfirmationFailedError(
            "koden stemmer ikke. Sjekk at klokken på enheten er riktig og prøv igjen."
        )

    # Conditional UPDATE ensures two concurrent confirmation requests carrying
    # the same first code cannot both succeed and overwrite each other's
    # freshly generated recovery codes.
    confirmed = await db.execute(
        update(UserTotp)
        .where(UserTotp.id == row.id, UserTotp.confirmed_at.is_(None))
        .values(confirmed_at=now, last_used_step=matched_step)
        .execution_options(synchronize_session="fetch")
    )
    if int(getattr(confirmed, "rowcount", 0) or 0) != 1:
        current = await _get_user_totp(db, locked_user.id)
        if current is not None and current.confirmed_at is not None:
            raise TotpAlreadyEnabledError("tofaktorautentisering er allerede slått på for kontoen")
        raise TotpNotPendingError("start oppsettet av tofaktorautentisering først")

    # Discard any pending step-2 email-OTP login challenges minted before TOTP activation.
    await db.execute(delete(TotpLoginChallenge).where(TotpLoginChallenge.user_id == locked_user.id))
    locked_user.failed_login_attempts = 0
    locked_user.locked_until = None
    return await _replace_recovery_codes(db, locked_user.id)


async def verify_second_factor(db: AsyncSession, user: User, *, code: str | None) -> bool:
    """Require a valid 6-digit TOTP code or unused recovery code if TOTP is active.

    Returns ``True`` when the user had confirmed TOTP and passed verification,
    ``False`` when the user does not have confirmed TOTP enabled.
    """
    # Lock User FOR UPDATE so concurrent confirm_setup cannot activate 2FA
    # between this check returning False and the caller's downstream mutation
    # (account erasure, email change, biometric/passkey enrollment).
    fresh_user = await _lock_user(db, user.id)
    row = await _get_user_totp(db, fresh_user.id)
    if row is None or row.confirmed_at is None:
        return False
    now = utc_now()
    if fresh_user.locked_until is not None and as_utc(fresh_user.locked_until) > now:
        raise AccountLockedError("kontoen er midlertidig låst etter for mange forsøk")
    if not code or not code.strip():
        raise InvalidTotpCodeError(
            "skriv inn en 6-sifret engangskode eller gjenopprettingskode for å bekrefte"
        )
    secret = open_secret(row.secret_encrypted)
    matched_step = verify_totp(secret, code, now=now, last_used_step=row.last_used_step)
    verified_ok = False
    if matched_step is not None:
        updated = await db.execute(
            update(UserTotp)
            .where(
                UserTotp.id == row.id,
                UserTotp.confirmed_at.is_not(None),
                or_(UserTotp.last_used_step.is_(None), UserTotp.last_used_step < matched_step),
            )
            .values(last_used_step=matched_step)
        )
        if getattr(updated, "rowcount", 0) == 1:
            verified_ok = True
    if not verified_ok:
        digest = hash_recovery_code(code)
        recovery_row = await db.scalar(
            select(UserRecoveryCode).where(
                UserRecoveryCode.user_id == fresh_user.id,
                UserRecoveryCode.code_hash == digest,
                UserRecoveryCode.consumed_at.is_(None),
            )
        )
        if recovery_row is not None:
            spent = await db.execute(
                update(UserRecoveryCode)
                .where(
                    UserRecoveryCode.id == recovery_row.id,
                    UserRecoveryCode.consumed_at.is_(None),
                )
                .values(consumed_at=now)
            )
            if getattr(spent, "rowcount", 0) == 1:
                verified_ok = True
    if not verified_ok:
        await service.record_failed_login(db, fresh_user)
        await db.commit()
        raise InvalidTotpCodeError("feil engangskode eller gjenopprettingskode")
    fresh_user.failed_login_attempts = 0
    fresh_user.locked_until = None
    return True


async def regenerate_recovery_codes(
    db: AsyncSession,
    user: User,
    *,
    password: str | None,
    code: str | None = None,
    session: UserSession,
) -> list[str]:
    """Replace all recovery codes with 8 fresh ones after confirming password + 2FA."""
    await _require_password_account(db, user)
    row = await _get_user_totp(db, user.id)
    if row is None or row.confirmed_at is None:
        raise TotpNotEnabledError("tofaktorautentisering er ikke slått på for kontoen")

    await service.confirm_identity(
        db,
        user,
        password=password,
        session=session,
        action="lage nye gjenopprettingskoder",
    )
    locked_user = await _lock_user(db, user.id)
    await _require_password_account(db, locked_user)
    if not await verify_second_factor(db, locked_user, code=code):
        raise TotpNotEnabledError("tofaktorautentisering er ikke slått på for kontoen")
    await db.execute(delete(TotpLoginChallenge).where(TotpLoginChallenge.user_id == locked_user.id))
    return await _replace_recovery_codes(db, locked_user.id)


async def disable_totp(
    db: AsyncSession,
    user: User,
    *,
    password: str | None,
    code: str | None = None,
    session: UserSession,
) -> None:
    """Turn off TOTP and remove all secrets, recovery codes, and login challenges."""
    if await service.is_bankid_account(db, user.id):
        raise BankidAccountError(
            "kontoen logger inn med BankID og bruker ikke tofaktorautentisering her"
        )
    row = await _get_user_totp(db, user.id)
    if row is None or row.confirmed_at is None:
        raise TotpNotEnabledError("tofaktorautentisering er ikke slått på for kontoen")

    await service.confirm_identity(
        db,
        user,
        password=password,
        session=session,
        action="slå av tofaktorautentisering",
    )
    locked_user = await _lock_user(db, user.id)
    if await service.is_bankid_account(db, locked_user.id):
        raise BankidAccountError(
            "kontoen logger inn med BankID og bruker ikke tofaktorautentisering her"
        )
    if not await verify_second_factor(db, locked_user, code=code):
        raise TotpNotEnabledError("tofaktorautentisering er ikke slått på for kontoen")
    await clear_totp_for_user(db, locked_user.id)
    await db.flush()


async def issue_login_challenge(
    db: AsyncSession, user: User, *, issue_bearer_token: bool
) -> IssuedTotpChallenge:
    """Create a short-lived step-2 login challenge after password verification."""
    if not user.is_active or user.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    settings = get_settings()
    now = utc_now()
    # Sweep expired challenges for this account opportunistically.
    await db.execute(
        delete(TotpLoginChallenge)
        .where(TotpLoginChallenge.user_id == user.id, TotpLoginChallenge.expires_at <= now)
        .execution_options(synchronize_session=False)
    )
    token = generate_token()
    expires_at = now + timedelta(minutes=settings.totp_challenge_lifetime_minutes)
    db.add(
        TotpLoginChallenge(
            user_id=user.id,
            token_hash=hash_token(token),
            issue_bearer_token=issue_bearer_token,
            attempts=0,
            created_at=now,
            expires_at=expires_at,
        )
    )
    await db.flush()
    return IssuedTotpChallenge(token=token, expires_at=expires_at)


async def issue_email_otp_challenge(
    db: AsyncSession, user: User, *, issue_bearer_token: bool
) -> IssuedEmailOtpChallenge:
    """Create a 10-minute single-use email-OTP challenge after password verification.

    Retires any earlier unspent email-OTP challenges for ``user`` so only the
    most recently emailed 6-digit code works.
    """
    if not user.is_active or user.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    settings = get_settings()
    now = utc_now()
    await db.execute(
        delete(TotpLoginChallenge)
        .where(
            TotpLoginChallenge.user_id == user.id,
            or_(
                TotpLoginChallenge.expires_at <= now,
                TotpLoginChallenge.email_code_hash.is_not(None),
            ),
        )
        .execution_options(synchronize_session=False)
    )
    token = generate_token()
    code = f"{secrets.randbelow(1_000_000):06d}"
    expires_at = now + timedelta(minutes=settings.email_otp_lifetime_minutes)
    db.add(
        TotpLoginChallenge(
            user_id=user.id,
            token_hash=hash_token(token),
            email_code_hash=_hash_email_otp(token, code),
            issue_bearer_token=issue_bearer_token,
            attempts=0,
            created_at=now,
            expires_at=expires_at,
        )
    )
    await db.flush()
    return IssuedEmailOtpChallenge(token=token, code=code, expires_at=expires_at)


async def verify_login_challenge(
    db: AsyncSession, *, challenge_token: str, code: str
) -> VerifiedTotpLogin:
    """Complete step 2 of password login with a 6-digit TOTP code or recovery code."""
    settings = get_settings()
    now = utc_now()
    invalid_challenge = InvalidTotpChallengeError(
        "innloggingssteget er ugyldig eller utløpt. Logg inn på nytt med e-post og passord."
    )

    token = challenge_token.strip()
    challenge = await db.scalar(
        select(TotpLoginChallenge).where(TotpLoginChallenge.token_hash == hash_token(token))
    )
    if (
        challenge is None
        or challenge.consumed_at is not None
        or as_utc(challenge.expires_at) <= now
        or challenge.attempts >= settings.totp_challenge_max_attempts
    ):
        raise invalid_challenge

    # Lock User FOR UPDATE BEFORE mutating TotpLoginChallenge so the lock order
    # (User -> TotpLoginChallenge) matches every other credential/2FA mutation
    # (avoiding PostgreSQL deadlock inversion) and observes concurrent
    # deactivation, BankID switches, lockouts, or TOTP/email-verification changes.
    user = await db.scalar(
        select(User)
        .where(User.id == challenge.user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if user is None:
        raise invalid_challenge
    if not user.is_active or user.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    if await service.is_bankid_account(db, user.id):
        raise BankidAccountError("kontoen logger inn med BankID, så logg inn med BankID")

    now = utc_now()
    if user.locked_until is not None and as_utc(user.locked_until) > now:
        raise AccountLockedError("kontoen er midlertidig låst etter for mange forsøk")

    # Reload the challenge under the User lock so concurrent deletion (password
    # change/reset, TOTP transition, revoke-others), consumption, or expiry is
    # observed before claiming an attempt slot.
    challenge = await db.scalar(
        select(TotpLoginChallenge)
        .where(TotpLoginChallenge.id == challenge.id)
        .execution_options(populate_existing=True)
    )
    if (
        challenge is None
        or challenge.consumed_at is not None
        or as_utc(challenge.expires_at) <= now
        or challenge.attempts >= settings.totp_challenge_max_attempts
    ):
        raise invalid_challenge

    is_email_otp = challenge.email_code_hash is not None
    totp_row = await _get_user_totp(db, user.id)
    if is_email_otp:
        # Fail closed if the address is no longer verified or the user enrolled
        # authenticator-app TOTP since step 1.
        if user.email_verified_at is None or (totp_row is not None and totp_row.confirmed_at):
            raise invalid_challenge
    elif totp_row is None or totp_row.confirmed_at is None:
        raise invalid_challenge

    # Atomically claim one attempt slot BEFORE verifying the code so concurrent
    # bursts with the same challenge_token cannot exceed totp_challenge_max_attempts (SEC-07).
    claimed_attempts = await db.scalar(
        update(TotpLoginChallenge)
        .where(
            TotpLoginChallenge.id == challenge.id,
            TotpLoginChallenge.consumed_at.is_(None),
            TotpLoginChallenge.expires_at > now,
            TotpLoginChallenge.attempts < settings.totp_challenge_max_attempts,
        )
        .values(attempts=TotpLoginChallenge.attempts + 1)
        .returning(TotpLoginChallenge.attempts)
        .execution_options(synchronize_session="fetch")
    )
    if claimed_attempts is None:
        raise invalid_challenge

    verified_ok = False
    used_recovery = False

    if is_email_otp:
        cleaned = "".join(ch for ch in code if ch not in " \t\r\n-")
        expected_hash = challenge.email_code_hash or ""
        if len(cleaned) == 6 and cleaned.isascii() and cleaned.isdigit():
            verified_ok = hmac.compare_digest(expected_hash, _hash_email_otp(token, cleaned))
    else:
        assert totp_row is not None  # noqa: S101 - guarded above
        # 1. Try 6-digit TOTP code with +-1 step skew and monotonic replay check.
        secret = open_secret(totp_row.secret_encrypted)
        matched_step = verify_totp(secret, code, now=now, last_used_step=totp_row.last_used_step)

        if matched_step is not None:
            # Conditional update guarantees two concurrent requests carrying the
            # same 6-digit code cannot both succeed.
            updated = await db.execute(
                update(UserTotp)
                .where(
                    UserTotp.id == totp_row.id,
                    UserTotp.confirmed_at.is_not(None),
                    or_(UserTotp.last_used_step.is_(None), UserTotp.last_used_step < matched_step),
                )
                .values(last_used_step=matched_step)
            )
            if getattr(updated, "rowcount", 0) == 1:
                verified_ok = True

        # 2. Fall back to single-use recovery code if TOTP did not match.
        if not verified_ok:
            digest = hash_recovery_code(code)
            recovery_row = await db.scalar(
                select(UserRecoveryCode).where(
                    UserRecoveryCode.user_id == user.id,
                    UserRecoveryCode.code_hash == digest,
                    UserRecoveryCode.consumed_at.is_(None),
                )
            )
            if recovery_row is not None:
                spent = await db.execute(
                    update(UserRecoveryCode)
                    .where(
                        UserRecoveryCode.id == recovery_row.id,
                        UserRecoveryCode.consumed_at.is_(None),
                    )
                    .values(consumed_at=now)
                )
                if getattr(spent, "rowcount", 0) == 1:
                    verified_ok = True
                    used_recovery = True

    if not verified_ok:
        if int(claimed_attempts) >= settings.totp_challenge_max_attempts:
            await db.execute(
                update(TotpLoginChallenge)
                .where(
                    TotpLoginChallenge.id == challenge.id,
                    TotpLoginChallenge.consumed_at.is_(None),
                )
                .values(consumed_at=now)
            )
        await service.record_failed_login(db, user)
        # Committed here so both the challenge attempt cap and the per-account
        # lockout survive the request's rollback.
        await db.commit()
        raise InvalidTotpCodeError(
            "feil engangskode" if is_email_otp else "feil engangskode eller gjenopprettingskode"
        )

    # Atomically consume the challenge so two simultaneous valid codes on the
    # same challenge token cannot mint two sessions.
    consumed = await db.execute(
        update(TotpLoginChallenge)
        .where(
            TotpLoginChallenge.id == challenge.id,
            TotpLoginChallenge.consumed_at.is_(None),
            TotpLoginChallenge.expires_at > now,
        )
        .values(consumed_at=now)
        .execution_options(synchronize_session=False)
    )
    if getattr(consumed, "rowcount", 0) != 1:
        raise invalid_challenge

    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login_at = now
    await db.flush()
    return VerifiedTotpLogin(
        user=user,
        issue_bearer_token=challenge.issue_bearer_token,
        used_recovery_code=used_recovery,
        method="email" if is_email_otp else "totp",
    )

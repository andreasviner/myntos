"""Password registration, authentication, lockout throttling, and reauthentication."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.oauth_models import OAuthAuthCode
from myntos.auth.passwords import hashed, needs_rehash, verified
from myntos.auth.sessions import is_live as session_is_live
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.domain.identity.errors import (
    AccountDisabledError,
    AccountLockedError,
    BankidAccountError,
    EmailAlreadyRegisteredError,
    InvalidCredentialsError,
    NoPasswordSetError,
    ReauthenticationFailedError,
    ReauthenticationRequiredError,
)
from myntos.domain.identity.models import (
    EmailTokenPurpose,
    Organization,
    User,
    UserEmailToken,
    UserSession,
    UserTotp,
)
from myntos.domain.identity.service.common import (
    RECENT_LOGIN_WINDOW,
    _clean_name,
    get_user_by_email,
    is_bankid_account,
    revoke_pending_government_attempts,
    revoke_pending_login_challenges,
    revoke_pending_oauth_attempts,
    revoke_unconfirmed_totp,
    validate_email_address,
    validate_full_name,
)
from myntos.domain.identity.service.organizations import (
    create_organization,
    default_organization_name,
)


async def record_failed_login(db: AsyncSession, user: User) -> None:
    """Atomically increment failed_login_attempts and lock the account at the limit.

    Uses SQL-side ``UPDATE ... RETURNING`` so concurrent wrong guesses cannot
    suffer lost updates under READ COMMITTED isolation (SEC-07).
    """
    settings = get_settings()
    now = utc_now()
    next_attempts = await db.scalar(
        update(User)
        .where(User.id == user.id)
        .values(failed_login_attempts=User.failed_login_attempts + 1)
        .returning(User.failed_login_attempts)
        .execution_options(synchronize_session="fetch")
    )
    if int(next_attempts or 0) >= settings.login_max_failed_attempts:
        locked_until = now + timedelta(minutes=settings.login_lockout_minutes)
        await db.execute(
            update(User)
            .where(User.id == user.id)
            .values(locked_until=locked_until, failed_login_attempts=0)
            .execution_options(synchronize_session="fetch")
        )
        user.locked_until = locked_until
        user.failed_login_attempts = 0
    else:
        user.failed_login_attempts = int(next_attempts or 0)


async def _require_live_session(
    db: AsyncSession,
    session: UserSession,
    *,
    user_id: int,
    now: datetime,
    action: str,
) -> UserSession:
    """Reload ``session`` when persisted and ensure it has not been revoked or expired."""
    if session.id is None:
        return session
    fresh_session = await db.scalar(
        select(UserSession)
        .where(UserSession.id == session.id, UserSession.user_id == user_id)
        .execution_options(populate_existing=True)
    )
    if fresh_session is None or not session_is_live(fresh_session, now=now):
        raise ReauthenticationRequiredError(
            f"innloggingen er utløpt eller avsluttet. Logg inn på nytt for å {action}"
        )
    return fresh_session


async def confirm_identity(
    db: AsyncSession,
    user: User,
    *,
    password: str | None,
    session: UserSession,
    action: str,
    or_recent_login: bool = False,
) -> None:
    """Make sure the person doing ``action`` is the account's owner, not their session.

    For the two things a session alone may not do, because each is what a
    stolen cookie would be used for and neither can be taken back by the
    owner: deleting the account, and switching it to BankID, which removes the
    password and every other way in and so would hand a hijacked session the
    account for good. ``action`` completes "for å …" in the refusal.

    An account with a password must give it, every time: a stolen cookie is
    the threat, and a fresh login is no evidence against one. An account with
    no password has nothing to type, so it must have signed in within
    :data:`RECENT_LOGIN_WINDOW`, which means having just been through Google or
    whichever provider it uses.

    A wrong password counts towards the same lockout as a wrong login, so this
    cannot become an unthrottled way to test guesses from a hijacked session.

    ``or_recent_login`` lets an account with a password prove itself the way
    one without does, by having signed in within the window, when it sends no
    password. For deleting a company, which can be undone for five years (or
    loses nothing): a person who signs in with Google and once set a password
    they never use should not be stopped by it. Not for deleting the account
    or switching to BankID, which cannot be undone.
    """
    fresh_user = await db.scalar(
        select(User).where(User.id == user.id).execution_options(populate_existing=True)
    )
    if fresh_user is None or not fresh_user.is_active or fresh_user.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    now = utc_now()
    live_session = await _require_live_session(
        db, session, user_id=fresh_user.id, now=now, action=action
    )
    recent = now - as_utc(live_session.created_at) <= RECENT_LOGIN_WINDOW
    if fresh_user.has_password and or_recent_login and not password and recent:
        # Acquire User FOR UPDATE before authorizing via recent login so a
        # concurrent session revocation (revoke-others / password change) or
        # account deactivation cannot race under READ COMMITTED isolation.
        locked_user = await db.scalar(
            select(User)
            .where(User.id == fresh_user.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        after_now = utc_now()
        if locked_user is None or not locked_user.is_active or locked_user.deleted_at is not None:
            raise AccountDisabledError("kontoen er deaktivert")
        locked_session = await _require_live_session(
            db, live_session, user_id=locked_user.id, now=after_now, action=action
        )
        if after_now - as_utc(locked_session.created_at) > RECENT_LOGIN_WINDOW:
            raise ReauthenticationRequiredError(
                f"skriv inn passordet ditt, eller logg inn på nytt, for å {action}"
            )
        return
    if fresh_user.has_password:
        if fresh_user.locked_until is not None and as_utc(fresh_user.locked_until) > now:
            raise AccountLockedError("kontoen er midlertidig låst etter for mange forsøk")
        if not password:
            raise ReauthenticationRequiredError(
                f"skriv inn passordet ditt, eller logg inn på nytt, for å {action}"
                if or_recent_login
                else f"skriv inn passordet ditt for å {action}"
            )
        checked_hash = fresh_user.password_hash
        if not await verified(password, checked_hash):
            await record_failed_login(db, fresh_user)
            # Committed for the reason authenticate_with_password commits: the
            # request is about to fail, and its rollback would otherwise
            # discard the counter that makes the lockout work.
            await db.commit()
            raise ReauthenticationFailedError("feil passord")
        # Lock User FOR UPDATE after CPU-bound Argon2 verification and re-read
        # both User and UserSession under the lock so a concurrent password
        # change/reset, BankID switch, lockout, account erasure, or session
        # revocation holding User FOR UPDATE cannot slip past under PostgreSQL
        # READ COMMITTED isolation.
        after_user = await db.scalar(
            select(User)
            .where(User.id == fresh_user.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        after_now = utc_now()
        if after_user is None or not after_user.is_active or after_user.deleted_at is not None:
            raise AccountDisabledError("kontoen er deaktivert")
        if after_user.locked_until is not None and as_utc(after_user.locked_until) > after_now:
            raise AccountLockedError("kontoen er midlertidig låst etter for mange forsøk")
        if after_user.password_hash != checked_hash:
            raise ReauthenticationFailedError("feil passord")
        await _require_live_session(
            db, live_session, user_id=after_user.id, now=after_now, action=action
        )
        return
    if not recent:
        minutes = int(RECENT_LOGIN_WINDOW.total_seconds() // 60)
        raise ReauthenticationRequiredError(
            f"logg ut og inn igjen for å {action}. Det må gjøres innen {minutes} minutter "
            "etter innloggingen"
        )
    # Lock User FOR UPDATE on passwordless accounts as well so concurrent
    # session revocation, password addition (reset/switch-to-email), or account
    # deactivation is observed before the caller performs its destructive write.
    locked_user = await db.scalar(
        select(User)
        .where(User.id == fresh_user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    after_now = utc_now()
    if locked_user is None or not locked_user.is_active or locked_user.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    if locked_user.has_password and not or_recent_login:
        raise ReauthenticationRequiredError(f"skriv inn passordet ditt for å {action}")
    locked_session = await _require_live_session(
        db, live_session, user_id=locked_user.id, now=after_now, action=action
    )
    if after_now - as_utc(locked_session.created_at) > RECENT_LOGIN_WINDOW:
        minutes = int(RECENT_LOGIN_WINDOW.total_seconds() // 60)
        raise ReauthenticationRequiredError(
            f"logg ut og inn igjen for å {action}. Det må gjøres innen {minutes} minutter "
            "etter innloggingen"
        )


async def register_with_password(
    db: AsyncSession,
    *,
    email: str,
    full_name: str,
    password: str,
    organization_name: str | None = None,
    preferred_language: str = "nb",
) -> tuple[User, Organization]:
    """Create an account, its first organization, and the owner membership."""
    clean_name = validate_full_name(full_name)
    normalised = validate_email_address(email)
    # Hash before the existence check so a weak password is rejected on its own
    # terms rather than reported as a duplicate address.
    password_hash = await hashed(password)
    if await get_user_by_email(db, normalised) is not None:
        raise EmailAlreadyRegisteredError(normalised)

    lang = "en" if preferred_language == "en" else "nb"
    user = User(
        email=normalised,
        full_name=clean_name,
        password_hash=password_hash,
        preferred_language=lang,
    )
    try:
        async with db.begin_nested():
            db.add(user)
            await db.flush()
    except IntegrityError as error:
        # Two signups for the same address in the same instant. The unique index
        # is the arbiter; the check above only exists to give the loser a
        # sensible error instead of a 500.
        raise EmailAlreadyRegisteredError(normalised) from error

    clean_org_name = _clean_name(organization_name)
    organization = await create_organization(
        db,
        name=clean_org_name or default_organization_name(clean_name, normalised),
        owner=user,
        name_is_placeholder=clean_org_name is None,
    )
    return user, organization


async def authenticate_with_password(
    db: AsyncSession, *, email: str, password: str, expect_email_otp: bool = False
) -> User:
    """Verify an email/password pair and return the user.

    Raises :class:`InvalidCredentialsError` for an unknown address, a wrong
    password, and an account that has no password at all: one error for three
    cases, so the response cannot be used to enumerate accounts. The verify runs
    even when there is no user, so the *timing* cannot either.
    """
    normalised = validate_email_address(email)
    user = await get_user_by_email(db, normalised)
    now = utc_now()

    if (
        user is not None
        and user.deleted_at is None
        and user.password_hash is not None
        and user.locked_until is not None
        and as_utc(user.locked_until) > now
    ):
        raise AccountLockedError("kontoen er midlertidig låst etter for mange forsøk")

    checked_hash = user.password_hash if user else None
    if not await verified(password, checked_hash) or user is None:
        if user is not None and user.deleted_at is None and user.password_hash is not None:
            await record_failed_login(db, user)
            # Committed here, against the rule in the module docstring: the
            # request is about to fail, and the request-scoped rollback would
            # otherwise discard the counter that makes lockout work,
            # turning the throttle into a no-op.
            await db.commit()
        raise InvalidCredentialsError("feil e-postadresse eller passord")

    if not user.is_active or user.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")

    # Only reachable for a password that should not exist (see
    # is_bankid_account), and asked only once the password is known to be
    # right, so it changes nothing about what a stranger can learn. The
    # password is correct and is still not a way in.
    if await is_bankid_account(db, user.id):
        raise BankidAccountError("kontoen logger inn med BankID, så logg inn med BankID")

    # Argon2 parameters may have been raised since this hash was made; compute
    # the replacement outside any row lock and only write it if the account's
    # password hash is still unchanged under FOR UPDATE below.
    rehashed: str | None = None
    if checked_hash is not None and needs_rehash(checked_hash):
        rehashed = await hashed(password)

    # Lock and reload User after CPU-bound Argon2 work so a concurrent account
    # deactivation/erasure, BankID switch, password rotation, email change, or
    # lockout that committed during verification cannot be bypassed or
    # overwritten by a stale rehash/last_login_at write.
    locked_user = await db.scalar(
        select(User)
        .where(User.id == user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    now = utc_now()
    if locked_user is None or not locked_user.is_active or locked_user.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    if await is_bankid_account(db, locked_user.id):
        raise BankidAccountError("kontoen logger inn med BankID, så logg inn med BankID")
    if locked_user.locked_until is not None and as_utc(locked_user.locked_until) > now:
        raise AccountLockedError("kontoen er midlertidig låst etter for mange forsøk")
    if locked_user.password_hash != checked_hash or locked_user.email != normalised:
        raise InvalidCredentialsError("feil e-postadresse eller passord")

    if rehashed is not None:
        locked_user.password_hash = rehashed

    # When confirmed TOTP or default email-OTP 2FA is active, step 1 alone does
    # not complete sign-in: keep failed_login_attempts and last_login_at until
    # step 2 passes so repeated password logins with a stolen password cannot
    # reset the lockout counter between 2FA code guesses.
    totp_active = (
        await db.scalar(
            select(UserTotp.id).where(
                UserTotp.user_id == locked_user.id, UserTotp.confirmed_at.is_not(None)
            )
        )
        is not None
    )
    email_otp_active = (
        expect_email_otp
        and locked_user.email_verified
        and not locked_user.email.lower().endswith("@released.invalid")
    )
    if not totp_active and not email_otp_active:
        locked_user.failed_login_attempts = 0
        locked_user.locked_until = None
        locked_user.last_login_at = now
    return locked_user


async def change_password(db: AsyncSession, user: User, *, current: str, new: str) -> None:
    """Replace a user's password after re-checking the current one.

    A BankID account is refused before anything else, by name: it has no
    password to change, and "set one first" would be advice it cannot follow.
    """
    fresh_user = await db.scalar(
        select(User).where(User.id == user.id).execution_options(populate_existing=True)
    )
    if fresh_user is None or not fresh_user.is_active or fresh_user.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    if await is_bankid_account(db, fresh_user.id):
        raise BankidAccountError(
            "kontoen logger inn med BankID og har ikke passord. Vil du heller logge inn med "
            "e-post og passord, velg «Bytt til innlogging med e-post» under «Din konto»."
        )
    if fresh_user.password_hash is None:
        raise NoPasswordSetError(
            "kontoen har ikke passord, så logg inn med Google, eller sett et passord først"
        )
    # The same lockout as a login, for the reason confirm_identity gives: a
    # hijacked session could otherwise test guesses here without limit, and a
    # right one would also let it set a password that ends the owner's session.
    if fresh_user.locked_until is not None and as_utc(fresh_user.locked_until) > utc_now():
        raise AccountLockedError("kontoen er midlertidig låst etter for mange forsøk")
    checked_hash = fresh_user.password_hash
    if not await verified(current, checked_hash):
        await record_failed_login(db, fresh_user)
        # Committed because the request is about to fail, and its rollback
        # would discard the counter.
        await db.commit()
        raise InvalidCredentialsError("feil nåværende passord")
    new_hash = await hashed(new)
    # Lock the User row after CPU-bound Argon2 verification/hashing and re-check
    # state (including password_hash == checked_hash) so a concurrent password
    # reset/change, BankID switch, lockout, or GDPR erasure cannot be
    # overwritten by a stale hash computed before it committed.
    locked_user = await db.scalar(
        select(User)
        .where(User.id == fresh_user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_user is None or not locked_user.is_active or locked_user.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    if await is_bankid_account(db, locked_user.id):
        raise BankidAccountError(
            "kontoen logger inn med BankID og har ikke passord. Vil du heller logge inn med "
            "e-post og passord, velg «Bytt til innlogging med e-post» under «Din konto»."
        )
    if locked_user.password_hash is None:
        raise NoPasswordSetError(
            "kontoen har ikke passord, så logg inn med Google, eller sett et passord først"
        )
    if locked_user.locked_until is not None and as_utc(locked_user.locked_until) > utc_now():
        raise AccountLockedError("kontoen er midlertidig låst etter for mange forsøk")
    if locked_user.password_hash != checked_hash:
        raise InvalidCredentialsError("feil nåværende passord")
    locked_user.failed_login_attempts = 0
    locked_user.locked_until = None
    locked_user.password_hash = new_hash
    # Any open TOTP, biometric, passkey, ID-porten, or OAuth authorization
    # challenge (and any unconfirmed TOTP setup) was minted under the old password.
    await revoke_pending_login_challenges(db, locked_user.id)
    await revoke_unconfirmed_totp(db, locked_user.id)
    await db.execute(delete(OAuthAuthCode).where(OAuthAuthCode.user_id == locked_user.id))
    await revoke_pending_oauth_attempts(db, locked_user.id)
    await revoke_pending_government_attempts(db, locked_user.id)
    # Cancel any pending email-change, password-reset, or switch-to-password
    # links minted under the old password: our security alerts tell a user who
    # did not initiate a change to change their password, so changing the
    # password must immediately invalidate any outstanding reset or change link.
    await db.execute(
        update(UserEmailToken)
        .where(
            UserEmailToken.user_id == locked_user.id,
            UserEmailToken.purpose.in_(
                (
                    EmailTokenPurpose.CHANGE_EMAIL,
                    EmailTokenPurpose.RESET_PASSWORD,
                    EmailTokenPurpose.SWITCH_TO_PASSWORD,
                )
            ),
            UserEmailToken.consumed_at.is_(None),
        )
        .values(consumed_at=utc_now(), new_email=None)
    )

"""Password registration, authentication, lockout throttling, and reauthentication."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.oauth_models import OAuthAuthCode
from myntos.auth.passkey_models import PasskeyChallenge
from myntos.auth.passwords import hashed, needs_rehash, verified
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
    BiometricLoginChallenge,
    EmailTokenPurpose,
    Organization,
    TotpLoginChallenge,
    User,
    UserEmailToken,
    UserSession,
    UserTotp,
)
from myntos.domain.identity.service.common import (
    RECENT_LOGIN_WINDOW,
    get_user_by_email,
    is_bankid_account,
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
    now = utc_now()
    recent = now - as_utc(session.created_at) <= RECENT_LOGIN_WINDOW
    if user.has_password and or_recent_login and not password and recent:
        return
    if user.has_password:
        if user.locked_until is not None and as_utc(user.locked_until) > now:
            raise AccountLockedError("kontoen er midlertidig låst etter for mange forsøk")
        if not password:
            raise ReauthenticationRequiredError(
                f"skriv inn passordet ditt, eller logg inn på nytt, for å {action}"
                if or_recent_login
                else f"skriv inn passordet ditt for å {action}"
            )
        if not await verified(password, user.password_hash):
            await record_failed_login(db, user)
            # Committed for the reason authenticate_with_password commits: the
            # request is about to fail, and its rollback would otherwise
            # discard the counter that makes the lockout work.
            await db.commit()
            raise ReauthenticationFailedError("feil passord")
        return
    if not recent:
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
    db.add(user)
    try:
        await db.flush()
    except IntegrityError as error:
        # Two signups for the same address in the same instant. The unique index
        # is the arbiter; the check above only exists to give the loser a
        # sensible error instead of a 500.
        raise EmailAlreadyRegisteredError(normalised) from error

    organization = await create_organization(
        db,
        name=organization_name or default_organization_name(full_name, normalised),
        owner=user,
        name_is_placeholder=not organization_name,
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
        and user.password_hash is not None
        and user.locked_until is not None
        and as_utc(user.locked_until) > now
    ):
        raise AccountLockedError("kontoen er midlertidig låst etter for mange forsøk")

    if not await verified(password, user.password_hash if user else None) or user is None:
        if user is not None and user.password_hash is not None:
            await record_failed_login(db, user)
            # Committed here, against the rule in the module docstring: the
            # request is about to fail, and the request-scoped rollback would
            # otherwise discard the counter that makes lockout work,
            # turning the throttle into a no-op.
            await db.commit()
        raise InvalidCredentialsError("feil e-postadresse eller passord")

    if not user.is_active:
        raise AccountDisabledError("kontoen er deaktivert")

    # Only reachable for a password that should not exist (see
    # is_bankid_account), and asked only once the password is known to be
    # right, so it changes nothing about what a stranger can learn. The
    # password is correct and is still not a way in.
    if await is_bankid_account(db, user.id):
        raise BankidAccountError("kontoen logger inn med BankID, så logg inn med BankID")

    # Argon2 parameters may have been raised since this hash was made; the only
    # moment we hold the plaintext is right now.
    if user.password_hash is not None and needs_rehash(user.password_hash):
        user.password_hash = await hashed(password)

    # When confirmed TOTP or default email-OTP 2FA is active, step 1 alone does
    # not complete sign-in: keep failed_login_attempts and last_login_at until
    # step 2 passes so repeated password logins with a stolen password cannot
    # reset the lockout counter between 2FA code guesses.
    totp_active = (
        await db.scalar(
            select(UserTotp.id).where(
                UserTotp.user_id == user.id, UserTotp.confirmed_at.is_not(None)
            )
        )
        is not None
    )
    email_otp_active = (
        expect_email_otp
        and user.email_verified
        and not user.email.lower().endswith("@released.invalid")
    )
    if not totp_active and not email_otp_active:
        user.failed_login_attempts = 0
        user.locked_until = None
        user.last_login_at = now
    return user


async def change_password(db: AsyncSession, user: User, *, current: str, new: str) -> None:
    """Replace a user's password after re-checking the current one.

    A BankID account is refused before anything else, by name: it has no
    password to change, and "set one first" would be advice it cannot follow.
    """
    if await is_bankid_account(db, user.id):
        raise BankidAccountError(
            "kontoen logger inn med BankID og har ikke passord. Vil du heller logge inn med "
            "e-post og passord, velg «Bytt til innlogging med e-post» under «Din konto»."
        )
    if user.password_hash is None:
        raise NoPasswordSetError(
            "kontoen har ikke passord, så logg inn med Google, eller sett et passord først"
        )
    # The same lockout as a login, for the reason confirm_identity gives: a
    # hijacked session could otherwise test guesses here without limit, and a
    # right one would also let it set a password that ends the owner's session.
    if user.locked_until is not None and as_utc(user.locked_until) > utc_now():
        raise AccountLockedError("kontoen er midlertidig låst etter for mange forsøk")
    if not await verified(current, user.password_hash):
        await record_failed_login(db, user)
        # Committed because the request is about to fail, and its rollback
        # would discard the counter.
        await db.commit()
        raise InvalidCredentialsError("feil nåværende passord")
    user.failed_login_attempts = 0
    user.password_hash = await hashed(new)
    # Any open TOTP, biometric, passkey, or OAuth authorization challenge was
    # minted under the old password.
    await db.execute(delete(TotpLoginChallenge).where(TotpLoginChallenge.user_id == user.id))
    await db.execute(
        delete(BiometricLoginChallenge).where(BiometricLoginChallenge.user_id == user.id)
    )
    await db.execute(delete(PasskeyChallenge).where(PasskeyChallenge.user_id == user.id))
    await db.execute(delete(OAuthAuthCode).where(OAuthAuthCode.user_id == user.id))
    # Cancel any pending email-change links: our own security alert tells a
    # user who did not request an email change to change their password, so a
    # password change must immediately kill any attacker-initiated change link.
    await db.execute(
        update(UserEmailToken)
        .where(
            UserEmailToken.user_id == user.id,
            UserEmailToken.purpose == EmailTokenPurpose.CHANGE_EMAIL,
            UserEmailToken.consumed_at.is_(None),
        )
        .values(consumed_at=utc_now(), new_email=None)
    )

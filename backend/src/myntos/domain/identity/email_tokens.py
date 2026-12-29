"""Links mailed to an account's own address: confirming it, resetting a password, leaving BankID.

All three are the same mechanism with different stakes. A link is minted here, its
digest stored in :class:`~myntos.domain.identity.models.UserEmailToken`, and the
plaintext handed back exactly once for the caller to put in a message. Redeeming
it proves one thing only: that whoever clicked could read the inbox it was sent
to. Everything below follows from taking that literally.

**A confirmation link stamps ``email_verified_at`` and does nothing else.** It
does not sign anybody in. The link can be opened in a different browser from the
one that asked for it, or by a mail scanner following every URL in a message,
and neither should come out of it holding a session.

**A reset link is a password, so it is treated like one.** Thirty minutes by
default, spent the moment it is used, and every older reset link for the account
dies with it. Completing a reset also stamps the address as confirmed (the
person has just shown they read that inbox) and lifts the login lockout, because
the lockout bounds password *guessing* and nobody guessed anything here.
Revoking the account's sessions is the API layer's job, beside the identical
call after a password change, because sessions live in :mod:`myntos.auth`.

**Redeeming is a conditional update, not a read and then a write.** Two
requests carrying the same link at the same instant would both read
``consumed_at`` as empty; only one of them can win
``UPDATE ... WHERE consumed_at IS NULL``. That is what makes "single-use" true
under concurrency rather than merely under test.

**The anonymous request never says whether an address exists.**
:func:`request_password_reset` returns ``None`` for an unknown address, a
deactivated account and an account that has hit the hourly cap alike, and the
endpoint answers all of them with the same 202. See its docstring for what that
does and does not cover.

**A BankID account never gets a password from a reset.** BankID's terms forbid
using a BankID login to set up or restore a sign-in of our own (ID-veksling,
docs/integrations/bankid.md), and a reset link on an account BankID opened would
be exactly that. The request is answered the same way, and the inbox gets a
message saying the account signs in with BankID, with no link that sets
anything. The one way from BankID to a password is
:func:`request_switch_to_email`, which only a signed-in BankID account can ask
for, and which takes effect only when the link it mails is used.
"""

import secrets
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.oauth_models import OAuthAuthCode
from myntos.auth.passkey_models import PasskeyChallenge, PasskeyCredential
from myntos.auth.passwords import hashed, validate_password
from myntos.auth.tokens import generate_token, hash_token
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.domain.identity.errors import (
    AccountDisabledError,
    AccountMailRateLimitedError,
    BankidAccountError,
    EmailAlreadyRegisteredError,
    EmailAlreadyVerifiedError,
    IdentityNotFoundError,
    InvalidEmailError,
    InvalidEmailTokenError,
    ReleasedEmailMissingError,
)
from myntos.domain.identity.models import (
    BiometricDevice,
    BiometricLoginChallenge,
    EmailTokenPurpose,
    IdentityProvider,
    TotpLoginChallenge,
    User,
    UserEmailToken,
    UserGovernmentIdentity,
    UserIdentity,
    UserRecoveryCode,
    UserTotp,
)
from myntos.domain.identity.service import (
    get_user_by_email,
    is_bankid_account,
    revoke_pending_government_attempts,
    revoke_pending_oauth_attempts,
    revoke_unconfirmed_totp,
    validate_email_address,
)

_RATE_WINDOW = timedelta(hours=1)

# Cap email-change confirmation links at 24 hours so an unused change link does
# not stay valid in a second inbox longer than necessary.
EMAIL_CHANGE_LIFETIME_HOURS = 24

# The reserved domain assigned when the real owner of an inbox releases an
# unconfirmed address typed during a BankID signup. ``.invalid`` is reserved
# (RFC 2606), so mail can never be delivered to it, and pydantic's EmailStr /
# validate_email_address refuses it so nobody can pre-register it ahead of a
# release. Matches the reasoning of TOMBSTONE_EMAIL in erasure.py.
RELEASED_EMAIL_DOMAIN = "released.invalid"

_RELEASED_EMAIL_MISSING_DETAIL = (
    "kontoen har ingen e-postadresse ennå. Legg inn e-postadressen din under «Din konto» først."
)

_ACTIVE_LINK_PURPOSES = (
    EmailTokenPurpose.VERIFY_EMAIL,
    EmailTokenPurpose.RELEASE_UNCONFIRMED_EMAIL,
    EmailTokenPurpose.RESET_PASSWORD,
    EmailTokenPurpose.SWITCH_TO_PASSWORD,
    EmailTokenPurpose.CHANGE_EMAIL,
)


def released_unconfirmed_email(user_id: int) -> str:
    """Return a unique, non-routable placeholder email for a released BankID address."""
    return f"released-{user_id}-{secrets.token_hex(6)}@{RELEASED_EMAIL_DOMAIN}"


def is_released_placeholder_email(email: str) -> bool:
    """Whether ``email`` is a placeholder left after releasing an unconfirmed BankID address."""
    return email.lower().endswith(f"@{RELEASED_EMAIL_DOMAIN}")


@dataclass(frozen=True)
class IssuedLink:
    """A freshly minted link, for exactly one message.

    ``token`` is the only copy of the plaintext that will ever exist; the row
    holds its digest.
    """

    user: User
    token: str
    row: UserEmailToken


@dataclass(frozen=True)
class BankidNotice:
    """The answer to a reset request for a BankID account.

    The account has no password to reset and may not be given one this way, so
    what goes to the inbox says that it signs in with BankID and where to do
    it. When the account's email address has never been confirmed,
    ``release_token`` carries a single-use link letting the real owner of that
    inbox detach their address without touching or accessing the BankID account.
    """

    user: User
    release_token: str | None = None


@dataclass(frozen=True)
class EmailChangeResult:
    """Outcome of confirming a self-service email address change."""

    user: User
    old_email: str
    new_email: str
    old_email_verified: bool


def _lifetime(purpose: EmailTokenPurpose) -> timedelta:
    settings = get_settings()
    # Password-setting and unconfirmed-email release links are all short-lived
    # (30 minutes by default) so they do not sit live in an inbox for days.
    if purpose in (
        EmailTokenPurpose.RESET_PASSWORD,
        EmailTokenPurpose.SWITCH_TO_PASSWORD,
        EmailTokenPurpose.RELEASE_UNCONFIRMED_EMAIL,
    ):
        return timedelta(minutes=settings.password_reset_lifetime_minutes)
    if purpose == EmailTokenPurpose.CHANGE_EMAIL:
        hours = min(settings.email_verification_lifetime_hours, EMAIL_CHANGE_LIFETIME_HOURS)
        return timedelta(hours=hours)
    return timedelta(hours=settings.email_verification_lifetime_hours)


async def _recent_count(db: AsyncSession, user_id: int, purpose: EmailTokenPurpose) -> int:
    since = utc_now() - _RATE_WINDOW
    count = await db.scalar(
        select(func.count())
        .select_from(UserEmailToken)
        .where(
            UserEmailToken.user_id == user_id,
            UserEmailToken.purpose == purpose,
            UserEmailToken.created_at > since,
        )
    )
    return int(count or 0)


async def _retire_live_links(db: AsyncSession, user_id: int, purpose: EmailTokenPurpose) -> None:
    """Stamp every unspent link of ``purpose`` for this account as spent."""
    values: dict[str, object] = {"consumed_at": utc_now()}
    if purpose == EmailTokenPurpose.CHANGE_EMAIL:
        # Clear pending target email immediately on retirement for data minimization.
        values["new_email"] = None
    await db.execute(
        update(UserEmailToken)
        .where(
            UserEmailToken.user_id == user_id,
            UserEmailToken.purpose == purpose,
            UserEmailToken.consumed_at.is_(None),
        )
        .values(**values)
    )


async def retire_pending_credential_links(db: AsyncSession, user_id: int) -> None:
    """Cancel every pending email-change, password-reset, and switch-to-email link.

    Deliberately leaves ``VERIFY_EMAIL`` and ``RELEASE_UNCONFIRMED_EMAIL`` untouched:
    confirming an email grants no login, and a BankID squatter must not be able
    to invalidate the real inbox owner's release link by signing out other devices.
    """
    await db.execute(
        update(UserEmailToken)
        .where(
            UserEmailToken.user_id == user_id,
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


async def _retire_all_live_links(db: AsyncSession, user_id: int) -> None:
    """Stamp every unspent link of any redeemable purpose for ``user_id`` as spent."""
    await db.execute(
        update(UserEmailToken)
        .where(
            UserEmailToken.user_id == user_id,
            UserEmailToken.purpose.in_(_ACTIVE_LINK_PURPOSES),
            UserEmailToken.consumed_at.is_(None),
        )
        .values(consumed_at=utc_now(), new_email=None)
    )


async def _lock_active_user(db: AsyncSession, user_id: int) -> User:
    """Lock ``app_user`` ``FOR UPDATE`` and verify the account is still active and live.

    Serializes token minting, hourly caps, cooldown checks, and link retirement
    so concurrent requests for the same account cannot bypass limits or mint
    against stale post-Argon2 or concurrently released email state.
    """
    locked = await db.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None or not locked.is_active or locked.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    return locked


async def issue_link(db: AsyncSession, user: User, purpose: EmailTokenPurpose) -> IssuedLink:
    """Mint a link of ``purpose`` for ``user``'s current address.

    Raises :class:`AccountMailRateLimitedError` once the account has had
    ``account_mail_max_per_hour`` links of this kind in the last hour. Earlier
    unspent links of the same kind are retired first, so only the newest
    message in the inbox works.
    """
    locked_user = await _lock_active_user(db, user.id)
    settings = get_settings()
    if await _recent_count(db, locked_user.id, purpose) >= settings.account_mail_max_per_hour:
        raise AccountMailRateLimitedError(
            "du har bedt om for mange e-poster den siste timen, så vent litt og prøv igjen"
        )

    await _retire_live_links(db, locked_user.id, purpose)
    now = utc_now()
    token = generate_token()
    row = UserEmailToken(
        user_id=locked_user.id,
        purpose=purpose,
        email=locked_user.email,
        token_hash=hash_token(token),
        created_at=now,
        expires_at=now + _lifetime(purpose),
    )
    db.add(row)
    await db.flush()
    return IssuedLink(user=locked_user, token=token, row=row)


async def issue_verification_link(
    db: AsyncSession, user: User, *, enforce_cooldown: bool = False
) -> IssuedLink:
    """A confirmation link for a signed-in account whose address is unconfirmed.

    ``enforce_cooldown`` is set on the interactive resend route so rapid
    double-clicks wait ``email_verification_cooldown_seconds`` instead of
    burning the hourly quota in seconds.
    """
    locked_user = await _lock_active_user(db, user.id)
    if is_released_placeholder_email(locked_user.email):
        raise ReleasedEmailMissingError(_RELEASED_EMAIL_MISSING_DETAIL)
    if locked_user.email_verified:
        raise EmailAlreadyVerifiedError("e-postadressen er allerede bekreftet")
    if enforce_cooldown:
        cooldown_seconds = get_settings().email_verification_cooldown_seconds
        if cooldown_seconds > 0:
            latest_created = await db.scalar(
                select(func.max(UserEmailToken.created_at)).where(
                    UserEmailToken.user_id == locked_user.id,
                    UserEmailToken.purpose == EmailTokenPurpose.VERIFY_EMAIL,
                )
            )
            if latest_created is not None:
                elapsed = (utc_now() - as_utc(latest_created)).total_seconds()
                if elapsed < cooldown_seconds:
                    raise AccountMailRateLimitedError(
                        "vent et øyeblikk før du ber om en ny bekreftelseslenke"
                    )
    return await issue_link(db, locked_user, EmailTokenPurpose.VERIFY_EMAIL)


async def request_password_reset(
    db: AsyncSession, *, email: str
) -> IssuedLink | BankidNotice | None:
    """A reset link for ``email``, a BankID notice, or ``None`` without saying why.

    ``None`` covers an unknown address, a deactivated account and the hourly cap
    alike. The endpoint turns every one of them into the same 202 and sends the
    message off the request, so neither the body nor the time it takes to send a
    mail tells a stranger which addresses have accounts.

    What is left is a database write the unknown address does not get: one
    small insert, well inside the jitter of a request crossing the internet.
    Making the two paths identical would mean writing a decoy row for every
    address anyone types, which is a table of other people's addresses kept for
    no one's benefit.

    A Google or Microsoft account gets a link too. Following it sets a first
    password, which is what the person who owns that inbox would need if they
    lost access to their Google account, and is no more than the inbox already
    lets them do anywhere else.

    A BankID account does not (see the module docstring), and gets a
    :class:`BankidNotice` instead. The endpoint answers it with the same 202,
    and it costs the same one insert as a link, a ``bankid_notice`` row that
    the cap counts, so the database work does not tell the two apart either.
    """
    normalised = validate_email_address(email)
    user = await get_user_by_email(db, normalised)
    if user is None or not user.is_active or user.deleted_at is not None:
        return None
    try:
        locked_user = await _lock_active_user(db, user.id)
        if locked_user.email != normalised:
            return None
        if await is_bankid_account(db, locked_user.id):
            if is_released_placeholder_email(locked_user.email):
                return None
            if locked_user.email_verified:
                # The token is minted and dropped: the row exists for the cap, and
                # no message ever carries it. Verified addresses are never released.
                await issue_link(db, locked_user, EmailTokenPurpose.BANKID_NOTICE)
                return BankidNotice(user=locked_user)
            release_link = await issue_link(
                db, locked_user, EmailTokenPurpose.RELEASE_UNCONFIRMED_EMAIL
            )
            return BankidNotice(user=locked_user, release_token=release_link.token)
        return await issue_link(db, locked_user, EmailTokenPurpose.RESET_PASSWORD)
    except (AccountMailRateLimitedError, AccountDisabledError):
        return None


async def _redeem(db: AsyncSession, token: str, purpose: EmailTokenPurpose) -> User:
    """Spend ``token`` and return the account it belongs to, or refuse.

    Every refusal is the same :class:`InvalidEmailTokenError`.
    """
    refused = InvalidEmailTokenError("lenken er ugyldig, allerede brukt eller utløpt")
    row = await db.scalar(
        select(UserEmailToken).where(
            UserEmailToken.token_hash == hash_token(token),
            # The purpose is part of the key: a confirmation link must never
            # reset a password, whatever else is true about it.
            UserEmailToken.purpose == purpose,
        )
    )
    now = utc_now()
    if row is None or row.consumed_at is not None or as_utc(row.expires_at) <= now:
        raise refused

    user = await db.scalar(
        select(User)
        .where(User.id == row.user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    now = utc_now()
    if (
        user is None
        or not user.is_active
        or user.deleted_at is not None
        or user.email != row.email
        or as_utc(row.expires_at) <= now
    ):
        raise refused

    # The conditional update is the real single-use and expiry check; the read
    # above only turns the common refusals into a clear answer without a write.
    spent = await db.execute(
        update(UserEmailToken)
        .where(
            UserEmailToken.id == row.id,
            UserEmailToken.consumed_at.is_(None),
            UserEmailToken.expires_at > now,
        )
        .values(consumed_at=now, new_email=None)
        .execution_options(synchronize_session=False)
    )
    if getattr(spent, "rowcount", 0) != 1:
        raise refused
    return user


async def verify_email(db: AsyncSession, *, token: str) -> User:
    """Confirm the address a confirmation link was sent to."""
    user = await _redeem(db, token, EmailTokenPurpose.VERIFY_EMAIL)
    if user.email_verified_at is None:
        user.email_verified_at = utc_now()
    # Any other confirmation, unconfirmed-release, or pending email-change link
    # minted before ownership of this inbox was confirmed is retired immediately.
    await _retire_live_links(db, user.id, EmailTokenPurpose.VERIFY_EMAIL)
    await _retire_live_links(db, user.id, EmailTokenPurpose.RELEASE_UNCONFIRMED_EMAIL)
    await _retire_live_links(db, user.id, EmailTokenPurpose.CHANGE_EMAIL)
    return user


async def reset_password(db: AsyncSession, *, token: str, new_password: str) -> User:
    """Set a new password through a reset link.

    The password is checked against the policy before the link is spent, so a
    password that is too short costs the person a retry and not their link.

    Refused for a BankID account even with a good link. None should exist: a
    request for one gets a notice instead, and the switch to BankID retires any
    that were already in the inbox. This is the backstop for the one that got
    through anyway, and the refusal rolls back with the request, so the link is
    not spent by it.
    """
    validate_password(new_password)
    user = await _redeem(db, token, EmailTokenPurpose.RESET_PASSWORD)
    if await is_bankid_account(db, user.id):
        raise BankidAccountError(
            "kontoen logger inn med BankID og kan ikke få passord med denne lenken. Vil du "
            "heller logge inn med e-post og passord, velg «Bytt til innlogging med e-post» "
            "under «Din konto»."
        )
    user.password_hash = await hashed(new_password)
    if user.email_verified_at is None:
        # Until now nobody had shown the address was theirs, so any provider,
        # passkey, ID-porten link, or TOTP secret on the account was linked by
        # whoever squatted it. A Google/Microsoft login or passkey does not
        # check the password, and a squatter's TOTP secret would lock the real
        # owner out; strip all of them when the real owner reclaims the address.
        await db.execute(delete(UserIdentity).where(UserIdentity.user_id == user.id))
        await db.execute(
            delete(UserGovernmentIdentity).where(UserGovernmentIdentity.user_id == user.id)
        )
        await db.execute(delete(UserRecoveryCode).where(UserRecoveryCode.user_id == user.id))
        await db.execute(delete(UserTotp).where(UserTotp.user_id == user.id))
        await db.execute(delete(PasskeyCredential).where(PasskeyCredential.user_id == user.id))
        user.email_verified_at = utc_now()
    user.failed_login_attempts = 0
    user.locked_until = None
    # On already-verified accounts, confirmed two-factor authentication
    # (user_totp with confirmed_at set and user_recovery_code) and enrolled
    # passkeys are deliberately kept intact on a password reset so a
    # compromised email inbox cannot silently weaken MFA. Unconfirmed TOTP
    # setups, in-flight login challenges, unused ID-porten tokens, and pending
    # OAuth authorization codes minted under the old password are cleared.
    await revoke_unconfirmed_totp(db, user.id)
    await db.execute(delete(TotpLoginChallenge).where(TotpLoginChallenge.user_id == user.id))
    await db.execute(delete(PasskeyChallenge).where(PasskeyChallenge.user_id == user.id))
    await db.execute(delete(OAuthAuthCode).where(OAuthAuthCode.user_id == user.id))
    await revoke_pending_oauth_attempts(db, user.id)
    await revoke_pending_government_attempts(db, user.id)
    # Revoke enrolled mobile biometric devices on password reset so recovery
    # cleanly forces re-enrollment on mobile devices too.
    await db.execute(
        delete(BiometricLoginChallenge).where(BiometricLoginChallenge.user_id == user.id)
    )
    await db.execute(
        update(BiometricDevice)
        .where(BiometricDevice.user_id == user.id, BiometricDevice.revoked_at.is_(None))
        .values(revoked_at=utc_now())
    )
    # Retire all live links (reset, pending email-change, verification, and
    # release/switch links) now that the password was reset and the inbox proven.
    await _retire_all_live_links(db, user.id)
    return user


# --- Leaving BankID --------------------------------------------------------------
#
# The one step in Myntos where BankID is the gate to another way in: the person
# starts it signed in with BankID. It is built so that BankID is not what makes
# the password, because that would be ID-veksling. The request only mails a
# link to the address the account already has; nothing changes until somebody
# who can read that inbox follows it and chooses a password, and that is when
# BankID stops working. The link is the proof, exactly as it is for a reset,
# and a hijacked BankID session gets no further than sending it.


async def request_switch_to_email(db: AsyncSession, user: User) -> IssuedLink:
    """A link that moves ``user`` from BankID to e-mail and password.

    Mailed to the address on the account and to no other: the request takes
    none, so a session cannot point the link at an inbox of its choosing.
    Raises :class:`IdentityNotFoundError` for an account that does not sign in
    with BankID, which has nothing to leave, and
    :class:`AccountMailRateLimitedError` past the hourly cap, which a signed-in
    caller is told plainly.
    """
    locked_user = await _lock_active_user(db, user.id)
    if not await is_bankid_account(db, locked_user.id):
        raise IdentityNotFoundError(
            "kontoen logger ikke inn med BankID, så det er ingenting å bytte fra"
        )
    if is_released_placeholder_email(locked_user.email):
        raise ReleasedEmailMissingError(_RELEASED_EMAIL_MISSING_DETAIL)
    return await issue_link(db, locked_user, EmailTokenPurpose.SWITCH_TO_PASSWORD)


async def complete_switch_to_email(db: AsyncSession, *, token: str, new_password: str) -> User:
    """Set the password a switch link was for, and remove BankID from the account.

    In that order of proof and in one transaction: the link shows the inbox is
    the person's, the password becomes the way in, and the BankID link is
    deleted, so there is no moment when the account has both or neither. The
    address is stamped confirmed, the lockout lifted and every password link
    retired, as for a reset. Revoking every session is the API layer's job, as
    it is there.

    A link for an account that no longer signs in with BankID is refused like
    any unusable link: there is nothing left for it to do, and a link that set
    a password on an ordinary account would be a reset nobody asked for.
    """
    validate_password(new_password)
    user = await _redeem(db, token, EmailTokenPurpose.SWITCH_TO_PASSWORD)
    if not await is_bankid_account(db, user.id):
        raise InvalidEmailTokenError("lenken er ugyldig, allerede brukt eller utløpt")
    await db.execute(
        delete(UserIdentity).where(
            UserIdentity.user_id == user.id, UserIdentity.provider == IdentityProvider.BANKID
        )
    )
    user.password_hash = await hashed(new_password)
    if user.email_verified_at is None:
        user.email_verified_at = utc_now()
    user.failed_login_attempts = 0
    user.locked_until = None
    await db.execute(delete(TotpLoginChallenge).where(TotpLoginChallenge.user_id == user.id))
    await db.execute(delete(PasskeyChallenge).where(PasskeyChallenge.user_id == user.id))
    await db.execute(delete(OAuthAuthCode).where(OAuthAuthCode.user_id == user.id))
    await revoke_pending_oauth_attempts(db, user.id)
    await revoke_pending_government_attempts(db, user.id)
    await db.execute(
        delete(BiometricLoginChallenge).where(BiometricLoginChallenge.user_id == user.id)
    )
    await _retire_all_live_links(db, user.id)
    await db.flush()
    return user


# --- Releasing and replacing an unconfirmed BankID email address ----------------
#
# A BankID signup accepts whatever address the person types, unconfirmed. Because
# a password reset never reaches a BankID account (ID-veksling), the real owner
# of a mistyped or squatted address needs a way to free their address without
# touching or accessing the BankID account. Redeeming the single-use release link
# moves that BankID account onto a synthetic ``@released.invalid`` placeholder,
# leaving its BankID identity and accounting books completely intact; the BankID
# user can then enter their real email address on ``/konto/``.


async def release_unconfirmed_bankid_email(db: AsyncSession, *, token: str) -> User:
    """Release an unconfirmed email address held by a BankID account.

    Moves the BankID account onto a unique ``@released.invalid`` placeholder and
    retires every open email token for that account so the inbox's real owner
    can register their own account. Verified BankID addresses can never be
    released: raising :class:`InvalidEmailTokenError` rolls back the request.
    """
    user = await _redeem(db, token, EmailTokenPurpose.RELEASE_UNCONFIRMED_EMAIL)
    if (
        not await is_bankid_account(db, user.id)
        or user.email_verified_at is not None
        or is_released_placeholder_email(user.email)
    ):
        raise InvalidEmailTokenError("lenken er ugyldig, allerede brukt eller utløpt")
    user.email = released_unconfirmed_email(user.id)
    user.email_verified_at = None
    user.is_active = True
    await _retire_all_live_links(db, user.id)
    await db.flush()
    return user


async def update_unconfirmed_bankid_email(db: AsyncSession, user: User, *, new_email: str) -> User:
    """Set or replace an unconfirmed email address on an active BankID account.

    Allowed only while ``user`` is an active BankID account whose email address
    has not yet been confirmed (including after a release onto
    ``@released.invalid``). Retires all live email tokens once the address
    changes so stale links sent to the previous address stop working.
    """
    locked_user = await db.scalar(
        select(User)
        .where(User.id == user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_user is None or not locked_user.is_active or locked_user.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    if locked_user.email_verified_at is not None:
        raise EmailAlreadyVerifiedError(
            "e-postadressen er allerede bekreftet og kan ikke endres her"
        )
    if not await is_bankid_account(db, locked_user.id):
        raise IdentityNotFoundError(
            "bare BankID-kontoer med ubekreftet e-postadresse kan oppdatere adressen her"
        )
    normalised = validate_email_address(new_email)
    if normalised == locked_user.email:
        return locked_user
    if await get_user_by_email(db, normalised) is not None:
        raise EmailAlreadyRegisteredError("det finnes allerede en konto med denne e-postadressen.")
    try:
        async with db.begin_nested():
            locked_user.email = normalised
            locked_user.email_verified_at = None
            await db.flush()
    except IntegrityError as error:
        raise EmailAlreadyRegisteredError(
            "det finnes allerede en konto med denne e-postadressen."
        ) from error
    await _retire_all_live_links(db, locked_user.id)
    return locked_user


# --- Self-service verified email change ----------------------------------------
#
# Changing an account's email address is a two-step proof:
# 1. Authenticated human caller proves identity (current password when the
#    account has one, or recent login within 10 minutes on passwordless
#    federated accounts, plus TOTP if enabled) and supplies ``new_email``.
#    If ``new_email`` is already registered to another user, we record a spent
#    rate-limit row without storing the stranger's address and return ``None``
#    so no confirmation link reaches that stranger's inbox and callers cannot
#    enumerate registered accounts.
# 2. Whoever can read ``new_email`` redeems the single-use hashed token, which
#    atomically moves ``user.email`` to ``new_email``, marks it verified,
#    retires all other live email tokens, and clears in-flight login challenges.
#    Revoking all active sessions and alerting the old address happens at the
#    API layer beside the identical calls in password reset.


def validate_email_change_target(user: User, new_email: str) -> str:
    """Validate and normalise ``new_email``, refusing the user's current address."""
    normalised = validate_email_address(new_email)
    if normalised == user.email:
        raise InvalidEmailError("den nye e-postadressen må være forskjellig fra den nåværende")
    return normalised


async def request_email_change(
    db: AsyncSession, user: User, *, new_email: str
) -> IssuedLink | None:
    """Mint a single-use email-change token for ``user`` -> ``new_email``.

    Returns ``None`` (without mailing ``new_email``) when another account
    already owns ``new_email`` so authenticated users cannot enumerate which
    addresses are registered. Both branches enforce ``account_mail_max_per_hour``
    in the rolling hour window and retire any older unconsumed ``change_email``
    tokens for ``user``.
    """
    locked_user = await _lock_active_user(db, user.id)
    normalised = validate_email_change_target(locked_user, new_email)

    settings = get_settings()
    if (
        await _recent_count(db, locked_user.id, EmailTokenPurpose.CHANGE_EMAIL)
        >= settings.account_mail_max_per_hour
    ):
        raise AccountMailRateLimitedError(
            "du har bedt om for mange e-poster den siste timen, så vent litt og prøv igjen"
        )

    await _retire_live_links(db, locked_user.id, EmailTokenPurpose.CHANGE_EMAIL)
    now = utc_now()
    expires_at = now + _lifetime(EmailTokenPurpose.CHANGE_EMAIL)

    existing = await get_user_by_email(db, normalised)
    if existing is not None:
        # Record a pre-consumed sentinel row (with ``new_email=None`` so no
        # stranger's address is persisted) to keep rate-limiting and DB write
        # timing indistinguishable from an unclaimed target address.
        sentinel = UserEmailToken(
            user_id=locked_user.id,
            purpose=EmailTokenPurpose.CHANGE_EMAIL,
            email=locked_user.email,
            new_email=None,
            token_hash=hash_token(generate_token()),
            created_at=now,
            expires_at=expires_at,
            consumed_at=now,
        )
        db.add(sentinel)
        await db.flush()
        return None

    token = generate_token()
    row = UserEmailToken(
        user_id=locked_user.id,
        purpose=EmailTokenPurpose.CHANGE_EMAIL,
        email=locked_user.email,
        new_email=normalised,
        token_hash=hash_token(token),
        created_at=now,
        expires_at=expires_at,
    )
    db.add(row)
    await db.flush()
    return IssuedLink(user=locked_user, token=token, row=row)


async def confirm_email_change(db: AsyncSession, *, token: str) -> EmailChangeResult:
    """Redeem a single-use ``change_email`` link and update ``user.email``.

    Atomically claims the token via ``UPDATE ... WHERE consumed_at IS NULL``,
    verifies ``new_email`` is still unclaimed (handling concurrent races cleanly
    with :class:`EmailAlreadyRegisteredError`), updates ``user.email`` and
    stamps ``user.email_verified_at``, retires all other live email tokens, and
    clears in-flight login challenges while preserving memberships, linked OAuth
    identities (matched by ``provider_subject``), 2FA factors, and audit history.
    """
    refused = InvalidEmailTokenError("lenken er ugyldig, allerede brukt eller utløpt")
    row = await db.scalar(
        select(UserEmailToken).where(
            UserEmailToken.token_hash == hash_token(token),
            UserEmailToken.purpose == EmailTokenPurpose.CHANGE_EMAIL,
        )
    )
    now = utc_now()
    if (
        row is None
        or row.consumed_at is not None
        or as_utc(row.expires_at) <= now
        or not row.new_email
    ):
        raise refused

    try:
        target_email = validate_email_address(row.new_email)
    except InvalidEmailError as error:
        raise refused from error

    user = await db.scalar(
        select(User)
        .where(User.id == row.user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    now = utc_now()
    if (
        user is None
        or not user.is_active
        or user.deleted_at is not None
        or user.email != row.email
        or target_email == user.email
        or as_utc(row.expires_at) <= now
    ):
        raise refused

    spent = await db.execute(
        update(UserEmailToken)
        .where(
            UserEmailToken.id == row.id,
            UserEmailToken.consumed_at.is_(None),
            UserEmailToken.expires_at > now,
        )
        .values(consumed_at=now, new_email=None)
        .execution_options(synchronize_session=False)
    )
    if getattr(spent, "rowcount", 0) != 1:
        raise refused

    existing = await get_user_by_email(db, target_email)
    if existing is not None and existing.id != user.id:
        raise EmailAlreadyRegisteredError("det finnes allerede en konto med denne e-postadressen.")

    old_email = user.email
    old_email_verified = user.email_verified
    try:
        async with db.begin_nested():
            user.email = target_email
            user.email_verified_at = now
            await db.flush()
    except IntegrityError as error:
        raise EmailAlreadyRegisteredError(
            "det finnes allerede en konto med denne e-postadressen."
        ) from error

    # Retire any remaining live tokens minted for the old email address and
    # clear ephemeral in-flight login handshakes while keeping 2FA, passkeys,
    # OAuth identities, memberships, and accounting audit attribution intact.
    await _retire_all_live_links(db, user.id)
    await revoke_unconfirmed_totp(db, user.id)
    await db.execute(delete(TotpLoginChallenge).where(TotpLoginChallenge.user_id == user.id))
    await db.execute(delete(PasskeyChallenge).where(PasskeyChallenge.user_id == user.id))
    await db.execute(
        delete(BiometricLoginChallenge).where(BiometricLoginChallenge.user_id == user.id)
    )
    await db.execute(delete(OAuthAuthCode).where(OAuthAuthCode.user_id == user.id))
    await revoke_pending_oauth_attempts(db, user.id)
    await revoke_pending_government_attempts(db, user.id)
    return EmailChangeResult(
        user=user,
        old_email=old_email,
        new_email=target_email,
        old_email_verified=old_email_verified,
    )

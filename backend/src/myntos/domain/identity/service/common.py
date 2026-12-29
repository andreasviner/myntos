"""Email/slug normalisation, user lookup, and BankID account credential helpers."""

from __future__ import annotations

import re
import secrets
import unicodedata
from datetime import timedelta

from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.oauth_models import OAuthAuthCode
from myntos.auth.passkey_models import PasskeyChallenge, PasskeyCredential
from myntos.core.clock import utc_now
from myntos.domain.identity.errors import (
    AccountDisabledError,
    InvalidEmailError,
    InvalidFullNameError,
)
from myntos.domain.identity.models import (
    BiometricDevice,
    BiometricLoginChallenge,
    EmailTokenPurpose,
    GovernmentLoginAttempt,
    IdentityProvider,
    OAuthLoginAttempt,
    Organization,
    TotpLoginChallenge,
    User,
    UserEmailToken,
    UserIdentity,
    UserRecoveryCode,
    UserTotp,
)

# Norwegian letters have to be transliterated before Unicode decomposition:
# NFKD turns "å" into "a" + combining ring, which strips to "a" and loses the
# convention that "å" becomes "aa" in a Norwegian slug ("Håkon AS" → "haakon-as",
# not "hakon-as").
_SLUG_TRANSLITERATION = str.maketrans(
    {
        "æ": "ae",
        "ø": "oe",
        "å": "aa",
        "Æ": "ae",
        "Ø": "oe",
        "Å": "aa",
    }
)
_SLUG_MAX_LENGTH = 48
_SLUG_FALLBACK = "organisasjon"
_EMAIL_ADAPTER: TypeAdapter[EmailStr] = TypeAdapter(EmailStr)
FULL_NAME_MIN_LENGTH = 2
FULL_NAME_MAX_LENGTH = 120
# PostgreSQL ``int4`` upper bound; caller-supplied IDs outside 1..MAX_PG_INT32
# cannot exist and must fail closed as not-found/invalid instead of triggering
# ``asyncpg.DataError`` (HTTP 500).
MAX_PG_INT32 = 2_147_483_647


def is_valid_pg_int32(value: int) -> bool:
    """Whether ``value`` is a positive PostgreSQL 32-bit signed integer primary key."""
    return 1 <= value <= MAX_PG_INT32


# How recently an account with no password must have signed in before it may
# delete itself or switch to BankID. There is nothing to type, so a fresh login
# is the proof: ten minutes is long enough to sign in with Google and come
# back, and short enough that a laptop left open over lunch does not qualify.
RECENT_LOGIN_WINDOW = timedelta(minutes=10)


def normalise_email(email: str) -> str:
    """Fold an address to its stored form.

    Only case and surrounding whitespace. Nothing clever: stripping dots or
    ``+tag`` suffixes (a "same Gmail account" trick) would merge addresses that
    are distinct at other providers, and would make the address we store differ
    from the one the user typed and expects invitations at.
    """
    return email.strip().lower()


def validate_email_address(email: str) -> str:
    """Validate and normalise a user-supplied email address without DNS lookups.

    Raises :class:`InvalidEmailError` (a localized 422 domain refusal logged at
    WARNING) rather than letting Pydantic's ``EmailStr`` reject user typos from
    ``novalidate`` auth forms with an English 422 logged at ERROR on ``/drift/``.
    """
    normalised = normalise_email(email)
    if not normalised:
        raise InvalidEmailError("skriv inn en gyldig e-postadresse")
    try:
        validated = _EMAIL_ADAPTER.validate_python(normalised)
    except ValidationError as error:
        raise InvalidEmailError("skriv inn en gyldig e-postadresse") from error
    return normalise_email(str(validated))


def slugify(name: str) -> str:
    """A URL-safe handle derived from an organization name."""
    transliterated = name.strip().lower().translate(_SLUG_TRANSLITERATION)
    ascii_only = unicodedata.normalize("NFKD", transliterated).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_only).strip("-")[:_SLUG_MAX_LENGTH].strip("-")
    return slug or _SLUG_FALLBACK


def _is_control_or_line_break(ch: str) -> bool:
    """Whether ``ch`` is a C0/C1/DEL control char, Unicode line separator, or lone surrogate."""
    code = ord(ch)
    return code < 0x20 or 0x7F <= code <= 0x9F or 0xD800 <= code <= 0xDFFF or ch in "\u2028\u2029"


def _clean_name(name: str | None) -> str | None:
    """Whitespace-trimmed and control-char-free, or ``None`` for anything that is not a name.

    Strips C0, DEL, C1 (``0x80``-``0x9F``, including ``\\u0085`` NEL), and
    Unicode line/paragraph separators (``\\u2028``, ``\\u2029``) so NUL bytes
    never trigger PostgreSQL ``CharacterNotInRepertoireError`` and line breaks
    cannot spoof email headers or multi-line log output. An empty string from a
    form field somebody tabbed through is not a name, and storing one would
    make every later ``is not None`` check wrong.
    """
    if name is None:
        return None
    sanitized = "".join(" " if _is_control_or_line_break(ch) else ch for ch in name)
    trimmed = " ".join(sanitized.split())
    return trimmed or None


def validate_full_name(full_name: str) -> str:
    """Validate and normalise a user's self-service display name.

    Rejects C0/C1/DEL control characters (including NUL and NEL) and Unicode
    line breaks before whitespace normalisation so display names placed in
    account emails, PostgreSQL text columns, or audit logs can never inject
    headers, trigger encoding errors, or spoof multi-line content.
    """
    if any(_is_control_or_line_break(ch) for ch in full_name):
        raise InvalidFullNameError("navnet kan ikke inneholde linjeskift eller kontrolltegn")
    cleaned = " ".join(full_name.split())
    if not cleaned:
        raise InvalidFullNameError("skriv inn navnet ditt")
    if len(cleaned) < FULL_NAME_MIN_LENGTH:
        raise InvalidFullNameError("navnet må ha minst 2 tegn")
    if len(cleaned) > FULL_NAME_MAX_LENGTH:
        raise InvalidFullNameError("navnet kan være høyst 120 tegn")
    return cleaned


async def update_full_name(db: AsyncSession, user: User, *, full_name: str) -> User:
    """Update ``user.full_name`` without touching any organization or historical tombstone.

    Locks ``app_user`` ``FOR UPDATE`` before mutating so a concurrent GDPR
    account erasure (which preserves a tombstone ``full_name`` with
    ``deleted_at`` set) or deactivation cannot be overwritten by a stale
    pre-erasure ORM instance.
    """
    cleaned = validate_full_name(full_name)
    locked_user = await db.scalar(
        select(User)
        .where(User.id == user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_user is None or not locked_user.is_active or locked_user.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    locked_user.full_name = cleaned
    await db.flush()
    return locked_user


async def get_user_by_email(db: AsyncSession, email: str) -> User | None:
    user: User | None = await db.scalar(select(User).where(User.email == normalise_email(email)))
    return user


async def _unique_slug(db: AsyncSession, name: str) -> str:
    """A free slug for ``name``, disambiguated with a random suffix if taken."""
    base = slugify(name)
    candidate = base
    for _ in range(6):
        taken = await db.scalar(select(Organization.id).where(Organization.slug == candidate))
        if taken is None:
            return candidate
        # A counter would need a second query to find the highest one in use and
        # would still race; four hex characters do not.
        candidate = f"{base[: _SLUG_MAX_LENGTH - 5]}-{secrets.token_hex(2)}"
    raise RuntimeError("could not find a free organization slug")


# --- BankID accounts ------------------------------------------------------------
#
# BankID's merchant terms (Stø, April 2026, § 7.2) forbid ID-veksling without a
# separate permission: using a BankID login to activate, restore or raise the
# trust of a sign-in method of our own. Signing in with BankID every time is
# ordinary authentication; an account BankID set up, or vouched for, being used
# afterwards with a Myntos password is not. So BankID and every other way in are
# mutually exclusive on an account, and docs/integrations/bankid.md has the
# wording and the sources.
#
# An account is a BankID account when it has a bankid user_identity row, and
# nothing else marks it. A flag beside the row would be a second answer to the
# same question, and the day they disagreed one of them would be the one a
# password path forgot to read.


async def is_bankid_account(db: AsyncSession, user_id: int) -> bool:
    """Whether BankID is how this account signs in, and therefore the only way.

    Asked by every path that could give an account another way in, rather
    than only by the ones that create a BankID link, so the rule holds for a
    row written before it existed too: BankID sign-in was built on the same day
    the rule was decided, and an account linked that morning may still hold a
    password.
    """
    found = await db.scalar(
        select(UserIdentity.id).where(
            UserIdentity.user_id == user_id, UserIdentity.provider == IdentityProvider.BANKID
        )
    )
    return found is not None


async def revoke_pending_oauth_attempts(db: AsyncSession, user_id: int) -> None:
    """Delete unconsumed OIDC link and mobile-exchange attempts for ``user_id``.

    Pending ``LINK`` attempts (including Apple ``form_post``) and 2-minute
    mobile OAuth exchange codes can still attach providers or mint sessions
    after credentials change, so every credential-invalidation and
    session-revocation path clears them while leaving already-consumed
    replay-protection rows untouched.
    """
    await db.execute(
        delete(OAuthLoginAttempt).where(
            OAuthLoginAttempt.user_id == user_id,
            OAuthLoginAttempt.consumed_at.is_(None),
        )
    )


async def revoke_pending_oauth_codes(
    db: AsyncSession,
    user_id: int,
    *,
    company_id: int | None = None,
) -> None:
    """Delete unconsumed OAuth 2.1 MCP authorization codes for ``user_id``.

    Called alongside session revocation, TOTP state changes, and membership
    removal/downgrade so an authorization code minted from a revoked session or
    lost membership cannot later be exchanged for a fresh rotating agent key.
    """
    stmt = delete(OAuthAuthCode).where(
        OAuthAuthCode.user_id == user_id,
        OAuthAuthCode.consumed_at.is_(None),
    )
    if company_id is not None:
        stmt = stmt.where(OAuthAuthCode.company_id == company_id)
    await db.execute(stmt)


async def revoke_pending_login_challenges(db: AsyncSession, user_id: int) -> None:
    """Delete unconsumed TOTP/email-OTP, biometric, and passkey login challenges.

    Called alongside session revocation and password changes so an in-flight
    step-2 or passwordless login handshake started on another device cannot
    complete after the user signs out other devices or rotates credentials.
    """
    await db.execute(delete(TotpLoginChallenge).where(TotpLoginChallenge.user_id == user_id))
    await db.execute(
        delete(BiometricLoginChallenge).where(BiometricLoginChallenge.user_id == user_id)
    )
    await db.execute(delete(PasskeyChallenge).where(PasskeyChallenge.user_id == user_id))


async def revoke_unconfirmed_totp(db: AsyncSession, user_id: int) -> None:
    """Delete any unconfirmed TOTP setup row (``confirmed_at IS NULL``) for ``user_id``.

    Confirmed 2FA (``confirmed_at IS NOT NULL``) is deliberately left untouched
    so credential resets or session revocations never weaken active MFA, while
    any pending TOTP seed staged before a password change/reset, email change,
    or emergency session revocation cannot be confirmed afterwards.
    """
    await db.execute(
        delete(UserTotp).where(UserTotp.user_id == user_id, UserTotp.confirmed_at.is_(None))
    )


async def revoke_pending_government_attempts(db: AsyncSession, user_id: int) -> None:
    """Delete unused/in-flight ID-porten login attempts and tokens for ``user_id``.

    Called alongside session/credential invalidation and account reclaim so an
    in-flight or unspent ID-porten authorization token cannot survive a password
    reset, email change, BankID switch, session wipe, or squatter eviction.
    """
    await db.execute(
        delete(GovernmentLoginAttempt).where(
            GovernmentLoginAttempt.user_id == user_id,
            GovernmentLoginAttempt.used_at.is_(None),
        )
    )


async def _purge_non_federated_credentials(db: AsyncSession, user_id: int) -> None:
    """Remove passwordless/2FA/biometric/OAuth-code credentials owned by ``user_id``.

    Shared by switching to BankID-only sign-in (where BankID's terms require
    exclusive login) and reclaiming an unverified email account on first
    verified provider login (so a squatter's enrolled credentials cannot survive).
    """
    await revoke_pending_login_challenges(db, user_id)
    await revoke_pending_government_attempts(db, user_id)
    await db.execute(delete(UserRecoveryCode).where(UserRecoveryCode.user_id == user_id))
    await db.execute(delete(UserTotp).where(UserTotp.user_id == user_id))
    await db.execute(delete(BiometricDevice).where(BiometricDevice.user_id == user_id))
    await db.execute(delete(PasskeyCredential).where(PasskeyCredential.user_id == user_id))
    await db.execute(delete(OAuthAuthCode).where(OAuthAuthCode.user_id == user_id))
    await revoke_pending_oauth_attempts(db, user_id)
    # Also retire any live email-change, password-reset, or switch-to-password
    # tokens so a squatter on an unverified address cannot hijack the account
    # after the real owner reclaims it via Google/Microsoft/Apple (or BankID).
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


async def _become_bankid_only(db: AsyncSession, user: User, *, keep: UserIdentity) -> None:
    """Strip every way into ``user`` but the BankID link just made.

    The password goes, every other provider goes, and so does any unspent
    link that would set a password, because a reset mailed last week would
    otherwise turn back into a way in. The lockout is lifted with the password
    it was guarding. Ending the other sessions is the caller's job, beside the
    session it has to spare, because sessions live in :mod:`myntos.auth`.
    """
    user.password_hash = None
    user.failed_login_attempts = 0
    user.locked_until = None
    await db.execute(
        delete(UserIdentity).where(UserIdentity.user_id == user.id, UserIdentity.id != keep.id)
    )
    # Two-factor authentication, biometrics, passkeys, pending OAuth codes,
    # and password/email-change links belong to non-BankID sign-in flows only:
    # remove them so switching to BankID-only leaves no backdoor credential
    # that could resurrect if the account later switches back to email.
    await _purge_non_federated_credentials(db, user.id)
    await db.flush()

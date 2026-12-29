"""Federated identity sign-in, provider linking/unlinking, and ID-porten links."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.auth.oidc import OidcProfile
from myntos.core.clock import utc_now
from myntos.domain.identity.errors import (
    AccountDisabledError,
    BankidAccountError,
    EmailAlreadyRegisteredError,
    EmailBelongsToBankidAccountError,
    IdentityAlreadyLinkedError,
    IdentityNotFoundError,
    LastSignInMethodError,
    NoLinkedAccountError,
    UnverifiedProviderEmailError,
)
from myntos.domain.identity.models import (
    EmailTokenPurpose,
    IdentityProvider,
    OAuthLoginAttempt,
    User,
    UserEmailToken,
    UserGovernmentIdentity,
    UserIdentity,
)
from myntos.domain.identity.service.common import (
    _become_bankid_only,
    _clean_name,
    _purge_non_federated_credentials,
    get_user_by_email,
    is_bankid_account,
    normalise_email,
)
from myntos.domain.identity.service.organizations import (
    create_organization,
    default_organization_name,
)


@dataclass(frozen=True)
class ProviderSignIn:
    """Who signed in, and what the sign-in did to the account on the way."""

    user: User
    created: bool
    # The address was never confirmed, and the provider's verified claim just
    # took the account back from whoever made it. The caller ends every
    # session and stops every key, which live outside this module.
    reclaimed: bool


async def _identity_for(
    db: AsyncSession, provider: IdentityProvider, subject: str
) -> UserIdentity | None:
    """The link for one provider identity, with its account loaded."""
    identity: UserIdentity | None = await db.scalar(
        select(UserIdentity)
        .where(UserIdentity.provider == provider, UserIdentity.subject == subject)
        .options(selectinload(UserIdentity.user))
    )
    return identity


async def _try_sign_in_linked_provider(
    db: AsyncSession,
    provider: IdentityProvider,
    profile: OidcProfile,
    *,
    now: datetime,
) -> ProviderSignIn | None:
    """Resolve and lock an existing ``(provider, subject)`` link, or return ``None``.

    Locks ``app_user`` ``FOR UPDATE`` and reloads ``user_identity`` under lock
    so concurrent unlinks, BankID switches, or account deactivation/erasure
    cannot be bypassed or trigger ``StaleDataError``.
    """
    identity = await _identity_for(db, provider, profile.subject)
    if identity is None:
        return None
    locked_user = await db.scalar(
        select(User)
        .where(User.id == identity.user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_user is None:
        db.expunge(identity)
        return None
    if not locked_user.is_active or locked_user.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    # A Google/Microsoft/Apple link left on an account that has since become a
    # BankID account, which the switch to BankID deletes. See is_bankid_account
    # for why it is asked here anyway.
    if await is_bankid_account(db, locked_user.id):
        raise BankidAccountError("kontoen logger inn med BankID, så logg inn med BankID")
    live_identity = await db.scalar(
        select(UserIdentity)
        .where(
            UserIdentity.id == identity.id,
            UserIdentity.user_id == locked_user.id,
            UserIdentity.provider == provider,
            UserIdentity.subject == profile.subject,
        )
        .execution_options(populate_existing=True)
    )
    if live_identity is None:
        # The provider link was concurrently unlinked; expunge the stale ORM
        # instance so the caller can fall through to resolve cleanly by email.
        db.expunge(identity)
        return None
    live_identity.last_login_at = now
    if profile.email is not None:
        live_identity.email_at_provider = normalise_email(profile.email)
    locked_user.last_login_at = now
    return ProviderSignIn(locked_user, created=False, reclaimed=False)


async def sign_in_with_provider(
    db: AsyncSession,
    provider: IdentityProvider,
    profile: OidcProfile,
    *,
    allow_create: bool = True,
) -> ProviderSignIn:
    """Sign in (or sign up when ``allow_create=True``) with a verified provider profile.

    Three rules, and the middle one is the security-critical one:

    - A known ``sub`` signs in as its linked user. The email address is not
      consulted at all, so someone who changes their address at the provider
      keeps their account.
    - An unknown ``sub`` whose email matches an **existing** account is linked
      to it only if the provider says it verified that address. Otherwise
      anyone able to set ``someone@else.no`` on an account at a provider that
      does not check ownership could sign in as that Myntos user. This is the
      classic federated-login takeover (Microsoft's nOAuth advisory is the
      same bug), and refusing here is the whole defence.
    - An unknown ``sub`` with no matching account gets a new one when
      ``allow_create=True`` (web sign-in), verified or not. When
      ``allow_create=False`` (mobile companion login flows), unknown accounts
      are refused with :class:`NoLinkedAccountError` so the mobile app never
      creates new accounts or organizations on-device. The account is fresh
      when created on web, so there is nobody to take over; what an unverified
      address still allows is squatting an address in order to collect an
      organization invitation sent to it, and that is equally open through
      password signup, which also creates the account before the address is
      confirmed. What answers squatting is the reset link, which reaches the
      real owner (myntos.domain.identity.email_tokens), not a refusal at the
      door. Refusing here would therefore buy no security while making
      Microsoft sign-in impossible for anyone who has not switched on the
      ``xms_edov`` optional claim.

    ``email_verified_at`` is only stamped when the provider actually vouched,
    so the distinction survives in the record rather than being asserted by the
    act of signing in.

    **A verified claim on an unconfirmed account takes it back**, the way a
    completed reset does. Nobody had proved the address was theirs, so the
    password on the account is whoever signed up's, and so is any provider they
    linked. Stamping the address confirmed and leaving those in place was a
    takeover waiting for its victim: sign up as somebody's address, wait for
    them to press «Logg inn med Google», and read every set of books they are
    invited to afterwards. The password and every other link go here; the
    caller ends the sessions and keys (:attr:`ProviderSignIn.reclaimed`).

    **A BankID account is never reached this way**, verified address or not
    (:class:`EmailBelongsToBankidAccountError`): attaching Google to it would
    give it a second way in, which BankID's terms forbid. The unverified case
    is refused first, by the rule above, so a stranger with an address they do
    not own learns no more than that an account exists, which that rule already
    says.

    Only for providers that assert an address. One that does not (BankID) has
    nothing for the second and third rules to work with, and goes through
    :func:`sign_in_with_linked_identity` and
    :mod:`myntos.domain.identity.provider_signup` instead.
    """
    now = utc_now()
    linked = await _try_sign_in_linked_provider(db, provider, profile, now=now)
    if linked is not None:
        return linked

    email = normalise_email(profile.email) if profile.email is not None else ""
    if not email:
        if not allow_create:
            raise NoLinkedAccountError(
                "det finnes ingen konto knyttet til denne innloggingen ennå. "
                "Logg inn med e-post og passord hvis du allerede har en konto."
            )
        raise ValueError(f"{provider.value} asserts no email; it cannot sign in by address")

    user: User | None = None
    created = False
    reclaimed = False
    for _ in range(3):
        existing = await get_user_by_email(db, email)
        if existing is None and not allow_create:
            raise NoLinkedAccountError(
                "det finnes ingen konto knyttet til denne innloggingen ennå. "
                "Logg inn med e-post og passord hvis du allerede har en konto."
            )
        if existing is not None and not profile.email_verified:
            # A concurrent callback for this exact ``(provider, subject)`` may
            # have created and linked ``existing`` after our initial lookup;
            # resolve by linked identity before refusing as unverified email.
            raced = await _try_sign_in_linked_provider(db, provider, profile, now=now)
            if raced is not None:
                return raced
            raise UnverifiedProviderEmailError(
                "det finnes allerede en konto med denne e-postadressen, og "
                f"{provider.value} har ikke bekreftet at adressen tilhører deg"
            )

        if existing is None:
            raw_name = _clean_name(profile.full_name) or email.split("@", maxsplit=1)[0]
            candidate = User(
                email=email,
                full_name=raw_name[:255],
                # No password: this account can only be reached through the
                # provider until the user sets one.
                password_hash=None,
                email_verified_at=now if profile.email_verified else None,
            )
            try:
                async with db.begin_nested():
                    db.add(candidate)
                    await db.flush()
            except IntegrityError:
                # Another callback or signup for the same email committed between
                # our lookup and flush. Resolve cleanly instead of crashing 500.
                raced = await _try_sign_in_linked_provider(db, provider, profile, now=now)
                if raced is not None:
                    return raced
                continue
            user = candidate
            created = True
            break

        # Lock the target user row before inspecting email/BankID/provider
        # uniqueness or mutating verification state so concurrent email changes,
        # unconfirmed BankID email releases, or federated sign-ins/links on the
        # same account cannot mis-link across accounts, violate BankID
        # exclusivity, or crash on uq_user_identity_user_id.
        locked_user = await db.scalar(
            select(User)
            .where(User.id == existing.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked_user is None or locked_user.email != email:
            # The account was hard-deleted, changed its email, or released its
            # unconfirmed BankID address before we acquired the lock; never
            # link or reclaim an account that no longer owns ``email``.
            continue
        if not locked_user.is_active or locked_user.deleted_at is not None:
            raise AccountDisabledError("kontoen er deaktivert")
        user = locked_user
        created = False
        if await is_bankid_account(db, user.id):
            raise EmailBelongsToBankidAccountError(
                "kontoen med denne e-postadressen logger inn med BankID. "
                "Logg inn med BankID i stedet."
            )
        # Reload any existing link for this provider under the User lock BEFORE
        # checking ``email_verified_at is None`` so a concurrent callback for
        # the same ``(provider, subject)`` never falsely triggers a squatter
        # reclaim that wipes the user's own session, devices, and keys.
        existing_for_provider = await db.scalar(
            select(UserIdentity)
            .where(UserIdentity.user_id == user.id, UserIdentity.provider == provider)
            .execution_options(populate_existing=True)
        )
        if existing_for_provider is not None and existing_for_provider.subject == profile.subject:
            existing_for_provider.last_login_at = now
            existing_for_provider.email_at_provider = email
            if profile.email_verified and user.email_verified_at is None:
                user.email_verified_at = now
            user.last_login_at = now
            return ProviderSignIn(user, created=False, reclaimed=False)

        if user.email_verified_at is None:
            # A verified provider assertion is as good as the confirmation
            # link, and the person need not go and click one. It is also proof
            # the account was never theirs until now: see the docstring.
            user.email_verified_at = now
            user.password_hash = None
            user.failed_login_attempts = 0
            user.locked_until = None
            await db.execute(delete(UserIdentity).where(UserIdentity.user_id == user.id))
            # Drop any ID-porten identity linked by whoever squatted this
            # unverified address before the real inbox owner reclaimed it.
            await db.execute(
                delete(UserGovernmentIdentity).where(UserGovernmentIdentity.user_id == user.id)
            )
            # Purge all non-federated credentials so a squatter on an unverified
            # email cannot retain TOTP, biometric, passkey, ID-porten, or OAuth login paths.
            await _purge_non_federated_credentials(db, user.id)
            await db.execute(
                update(UserEmailToken)
                .where(
                    UserEmailToken.user_id == user.id,
                    UserEmailToken.purpose.in_(
                        (
                            EmailTokenPurpose.VERIFY_EMAIL,
                            EmailTokenPurpose.RELEASE_UNCONFIRMED_EMAIL,
                        )
                    ),
                    UserEmailToken.consumed_at.is_(None),
                )
                .values(consumed_at=now)
            )
            reclaimed = True
        elif existing_for_provider is not None:
            raise IdentityAlreadyLinkedError(
                "kontoen er allerede koblet til en annen innlogging av samme slag. Fjern den først."
            )
        break

    if user is None:
        raise EmailAlreadyRegisteredError(email)

    try:
        async with db.begin_nested():
            db.add(
                UserIdentity(
                    user_id=user.id,
                    provider=provider,
                    subject=profile.subject,
                    email_at_provider=email,
                    last_login_at=now,
                )
            )
            user.last_login_at = now
            await db.flush()
    except IntegrityError as error:
        raise IdentityAlreadyLinkedError(
            "denne innloggingen er allerede koblet til en annen Myntos-konto. "
            "Logg inn med den og fjern koblingen der først, eller bruk en annen."
        ) from error

    if created:
        await create_organization(
            db,
            name=default_organization_name(user.full_name, email),
            owner=user,
            name_is_placeholder=True,
        )
    return ProviderSignIn(user, created=created, reclaimed=reclaimed)


async def sign_in_with_linked_identity(
    db: AsyncSession, provider: IdentityProvider, subject: str
) -> User | None:
    """The account this provider identity is linked to, or ``None``.

    The whole rule for a provider that asserts no address (BankID): the
    ``sub`` is looked up, and nothing else is. There is no address to fall back
    on and no account is ever created here; an identity linked to nothing is
    the caller's to refuse or to hold for a signup, depending on which button
    the person pressed.
    """
    identity = await _identity_for(db, provider, subject)
    if identity is None:
        return None
    # Lock User FOR UPDATE and confirm the linked identity still exists under
    # lock so a concurrent switch-to-email (which deletes the BankID row) or
    # account deactivation/erasure cannot be bypassed.
    locked_user = await db.scalar(
        select(User)
        .where(User.id == identity.user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_user is None:
        db.expunge(identity)
        return None
    if not locked_user.is_active or locked_user.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    live_identity = await db.scalar(
        select(UserIdentity)
        .where(
            UserIdentity.id == identity.id,
            UserIdentity.user_id == locked_user.id,
            UserIdentity.provider == provider,
            UserIdentity.subject == subject,
        )
        .execution_options(populate_existing=True)
    )
    if live_identity is None:
        db.expunge(identity)
        return None
    now = utc_now()
    live_identity.last_login_at = now
    locked_user.last_login_at = now
    return locked_user


async def link_provider(
    db: AsyncSession, user: User, provider: IdentityProvider, profile: OidcProfile
) -> tuple[UserIdentity, bool]:
    """Attach a provider identity to the account that is signed in.

    Returns the identity and whether linking it made this a BankID account.

    This is the one way a BankID reaches an existing account, and the reason it
    is safe is that both halves were proved in the same flow: the person is
    signed in to this account (the caller checks that the session finishing
    the flow belongs to whoever started it), and has just authenticated as this
    identity. A typed address proves neither, which is why
    :mod:`myntos.domain.identity.provider_signup` never attaches to an
    existing account by one.

    **Linking BankID is a switch, not an addition.** The password and every
    other provider go in the same transaction, because an account that BankID
    vouched for must not go on opening with a password of ours (see
    :func:`is_bankid_account`). The person was warned, and proved it was them,
    before the flow started; the caller ends the other sessions and says so by
    mail. The other direction is refused: nothing is linked to a BankID account.

    Linking the identity that is already here is not an error: it is what
    pressing the button twice looks like.
    """
    # Serialize concurrent link/unlink calls on the same account so a BankID
    # switch cannot interleave with a concurrent Google/Microsoft/Apple link
    # and leave BankID alongside another sign-in method.
    locked_user = await db.scalar(
        select(User)
        .where(User.id == user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_user is None or not locked_user.is_active or locked_user.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    if provider is not IdentityProvider.BANKID and await is_bankid_account(db, locked_user.id):
        raise BankidAccountError(
            "kontoen logger inn med BankID, og bare med BankID, så ingen annen innlogging kan "
            "kobles til. Vil du heller bruke e-post, velg «Bytt til innlogging med e-post» først."
        )
    existing = await _identity_for(db, provider, profile.subject)
    if existing is not None:
        if existing.user_id == locked_user.id:
            return existing, False
        raise IdentityAlreadyLinkedError(
            "denne innloggingen er allerede koblet til en annen Myntos-konto. "
            "Logg inn med den og fjern koblingen der først, eller bruk en annen."
        )
    other = await db.scalar(
        select(UserIdentity.id).where(
            UserIdentity.user_id == locked_user.id, UserIdentity.provider == provider
        )
    )
    if other is not None:
        raise IdentityAlreadyLinkedError(
            "kontoen er allerede koblet til en annen innlogging av samme slag. Fjern den først."
        )

    now = utc_now()
    identity = UserIdentity(
        user_id=locked_user.id,
        provider=provider,
        subject=profile.subject,
        email_at_provider=normalise_email(profile.email) if profile.email else None,
        created_at=now,
    )
    # Use a savepoint so a concurrent cross-user race on (provider, subject)
    # rolls back only the nested insert and leaves the outer transaction intact.
    try:
        async with db.begin_nested():
            db.add(identity)
            await db.flush()
    except IntegrityError as error:
        raise IdentityAlreadyLinkedError(
            "denne innloggingen er allerede koblet til en annen Myntos-konto. "
            "Logg inn med den og fjern koblingen der først, eller bruk en annen."
        ) from error
    if provider is IdentityProvider.BANKID:
        await _become_bankid_only(db, locked_user, keep=identity)
        return identity, True
    return identity, False


async def list_identities(db: AsyncSession, user_id: int) -> list[UserIdentity]:
    """Every provider sign-in on the account, oldest first."""
    rows = await db.scalars(
        select(UserIdentity).where(UserIdentity.user_id == user_id).order_by(UserIdentity.id)
    )
    return list(rows)


def can_remove_identity(user: User, identities: list[UserIdentity], identity: UserIdentity) -> bool:
    """Whether ``identity``, one of ``identities``, may go and still leave a way in.

    A password counts, and so does any other linked provider. A reset link
    does not: it needs a deployment that sends mail, and an account should not
    depend on that to stay reachable.

    BankID never may. On a BankID account it is the only way in by rule, and
    the way out is the switch to e-mail, which removes it only once the mailed
    link has set a password.
    """
    if identity.provider is IdentityProvider.BANKID:
        return False
    return user.has_password or len(identities) > 1


async def unlink_provider(db: AsyncSession, user: User, provider: IdentityProvider) -> None:
    """Remove a provider sign-in, unless it is the last way into the account."""
    # Lock the user row before checking remaining sign-in methods so two
    # concurrent DELETE /account/identities/{provider} requests on a
    # passwordless account cannot both pass ``can_remove_identity`` and leave
    # zero ways into the account.
    locked_user = await db.scalar(
        select(User)
        .where(User.id == user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_user is None or not locked_user.is_active or locked_user.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    identities = await list_identities(db, locked_user.id)
    target = next((row for row in identities if row.provider == provider), None)
    if target is None:
        raise IdentityNotFoundError("kontoen har ingen slik innlogging")
    if target.provider is IdentityProvider.BANKID:
        raise BankidAccountError(
            "BankID er den eneste måten inn på kontoen og kan ikke fjernes direkte. Vil du heller "
            "logge inn med e-post og passord, velg «Bytt til innlogging med e-post»."
        )
    if not can_remove_identity(locked_user, identities, target):
        raise LastSignInMethodError(
            "dette er den eneste måten å logge inn på kontoen. Sett et passord eller "
            "koble til en annen innlogging først."
        )
    await db.delete(target)
    await db.execute(
        delete(OAuthLoginAttempt).where(
            OAuthLoginAttempt.user_id == locked_user.id,
            OAuthLoginAttempt.provider == provider,
            OAuthLoginAttempt.consumed_at.is_(None),
        )
    )
    await db.flush()


# --- The person behind the account ------------------------------------------------


async def link_government_identity(
    db: AsyncSession,
    *,
    user_id: int,
    pid: str | None = None,
    full_name: str | None = None,
    acr: str | None = None,
) -> UserGovernmentIdentity:
    """Record that ``user_id`` has proved, through ID-porten, who they are.

    Called by the ID-porten callback once and only once per login, after the
    assurance level has been checked: a login that did not reach the required
    level is not evidence of anything and must not leave a link behind.

    Idempotent by user: the row is created on the first login and updated on
    every one after it. Updated rather than added to, because the question it
    answers has one answer at a time. See
    :class:`~myntos.domain.identity.models.UserGovernmentIdentity` for why the
    pid is not unique across accounts and why a change of person is allowed
    rather than refused.

    ``full_name`` is ``None`` unless the deployment requests ID-porten's
    ``profile`` scope. A link with no name is still worth having, since it is
    what a submission is attributed to, but it cannot be matched against
    Enhetsregisteret, so the previous name is kept rather than blanked: a
    deployment that loses the scope should not silently lose every name it
    already learned.
    """
    # Lock app_user FOR UPDATE (canonical User -> UserGovernmentIdentity lock
    # order, matching erasure/reclaim) so a concurrent GDPR erasure tombstone,
    # account deactivation, or unverified-account reclaim can never have
    # Folkeregisteret PII written back onto it.
    locked_user = await db.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_user is None or not locked_user.is_active or locked_user.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")

    now = utc_now()
    existing = await db.scalar(
        select(UserGovernmentIdentity)
        .where(UserGovernmentIdentity.user_id == locked_user.id)
        .execution_options(populate_existing=True)
    )
    raw_cleaned = _clean_name(full_name)
    cleaned = raw_cleaned[:255] if raw_cleaned is not None else None
    _ = pid  # Intentionally never persisted in plaintext (personopplysningsloven § 12 / SEC-23).
    if existing is None:
        identity = UserGovernmentIdentity(
            user_id=locked_user.id,
            pid=None,
            full_name=cleaned,
            acr=acr,
            linked_at=now,
            verified_at=now,
        )
        try:
            async with db.begin_nested():
                db.add(identity)
                await db.flush()
            return identity
        except IntegrityError:
            existing = await db.scalar(
                select(UserGovernmentIdentity)
                .where(UserGovernmentIdentity.user_id == locked_user.id)
                .execution_options(populate_existing=True)
            )
            if existing is None:
                raise

    existing.pid = None
    if cleaned is not None:
        existing.full_name = cleaned
    existing.acr = acr
    existing.verified_at = now
    await db.flush()
    return existing


async def government_identity_for(db: AsyncSession, user_id: int) -> UserGovernmentIdentity | None:
    """The ID-porten link on one account, or ``None``."""
    identity: UserGovernmentIdentity | None = await db.scalar(
        select(UserGovernmentIdentity).where(UserGovernmentIdentity.user_id == user_id)
    )
    return identity

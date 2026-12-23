"""User account, federated provider identity, and ID-porten government identity models."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.identity.models.enums import EMAIL_LENGTH, IdentityProvider, _provider_type

if TYPE_CHECKING:
    from myntos.domain.identity.models.auth_methods import BiometricDevice, UserTotp
    from myntos.domain.identity.models.organizations import (
        CompanyMembership,
        OrganizationMembership,
    )
    from myntos.domain.identity.models.sessions import UserSession


class User(Base):
    """A person who can sign in.

    The table is ``app_user`` because ``user`` is a reserved word in
    PostgreSQL: usable when quoted, but it turns every hand-written query and
    every psql session into a quoting exercise.

    Timestamps default in Python rather than with ``server_default=now()``
    (which the ledger uses) for two reasons: the API echoes these values back
    inside the same request, and ``expires_at`` on the token tables is derived
    from the same clock as ``created_at``, so a CHECK comparing the two cannot
    trip on skew between the application and the database.
    """

    __tablename__ = "app_user"
    __table_args__ = (
        UniqueConstraint("email", name="uq_app_user_email"),
        # Uniqueness of an email address is meaningless if two rows can differ
        # only by case. Normalisation happens in
        # myntos.domain.identity.service.normalise_email; this is the backstop
        # that makes the unique constraint mean what it says.
        CheckConstraint("email = lower(email)", name="email_is_lowercase"),
        CheckConstraint(
            "preferred_language IN ('nb', 'en')",
            name="valid_preferred_language",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(EMAIL_LENGTH))
    # NULL until proven. Set immediately for provider logins (the provider
    # already verified it) and only after a confirmation round-trip for
    # password signups.
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    full_name: Mapped[str] = mapped_column(String(255))
    # UI, email, and AI response language preference ('nb' Norwegian Bokmål or
    # 'en' English). Defaults to 'nb' for all existing accounts.
    preferred_language: Mapped[str] = mapped_column(String(8), default="nb", server_default="nb")
    # Whether the user chose "Ikke vis igjen" on the external-AI data-training
    # warning when inviting an agent. Strictly independent of PSD2 approval
    # warnings on /godkjenning/, which always show before single PSD2 reads.
    hide_agent_invite_warning: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false()
    )
    # Whether the user chose "Ikke vis denne igjen" on the per-payment PSD2
    # transaction fee confirmation popup once the company's fee agreement is
    # accepted. Never bypasses the mandatory company fee agreement gate or
    # BankID SCA approval.
    hide_psd2_payment_fee_confirm: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false()
    )
    # Whether the user prefers picking a ledger account number directly from the
    # company's kontoplan (instead of the simplified cash-flow category list)
    # when booking incoming documents under Mottatt (/innkommende/) or Bank (/bank/).
    mottak_direct_account: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false()
    )
    # JSON list of allowlisted in-app navigation paths pinned in the user's
    # Favorites bar across devices (e.g. '["/bank/", "/timer/"]'). Strictly
    # account-level UI metadata; never stores company names or book data.
    favorite_nav_paths: Mapped[str | None] = mapped_column(Text, nullable=True)
    # NULL for accounts that only ever sign in through a provider. A NULL hash
    # must never authenticate (see myntos.auth.passwords.verify_password).
    password_hash: Mapped[str | None] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Per-account throttling of password guessing. This bounds an attack on one
    # known address; spraying many addresses from one source is an edge concern
    # and belongs in front of the application (Cloudflare rate limiting), not
    # in a table we would have to write on every request.
    failed_login_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Set when the person deleted their account and the row stayed behind as a
    # tombstone: the id and the name, nothing to sign in with, nothing to reach
    # them by. It stays only when a set of books still points at it (a voucher
    # they entered, a bilag they uploaded, a filing they made), because the
    # books must go on saying who registered each entry for as long as they are
    # kept, and NULL there would say "nobody knows". An account that touched no
    # books is deleted outright. See myntos.domain.identity.erasure and
    # docs/gdpr.md.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    identities: Mapped[list[UserIdentity]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    # At most one, and deleted with the account: a person's fødselsnummer is
    # kept because they linked it to *this* account, and that reason ends when
    # the account does.
    government_identity: Mapped[UserGovernmentIdentity | None] = relationship(
        back_populates="user", cascade="all, delete-orphan", uselist=False
    )
    memberships: Mapped[list[OrganizationMembership]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    # What the person may actually open. ``memberships`` above says whose
    # account they are on; this says which books they can read and write.
    company_memberships: Mapped[list[CompanyMembership]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    sessions: Mapped[list[UserSession]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    totp: Mapped[UserTotp | None] = relationship(
        back_populates="user", cascade="all, delete-orphan", uselist=False
    )
    biometric_devices: Mapped[list[BiometricDevice]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )

    @property
    def has_password(self) -> bool:
        return self.password_hash is not None

    @property
    def email_verified(self) -> bool:
        return self.email_verified_at is not None


class UserIdentity(Base):
    """A federated login linked to a :class:`User`.

    For BankID this row is everything Myntos keeps about the login: which
    account, and the broker's ``sub``. Not the fødselsnummer (never requested),
    and not the birth date or the name the broker also sends (the name is read
    once, at signup, to name a new account, and otherwise dropped). See
    docs/gdpr.md.
    """

    __tablename__ = "user_identity"
    __table_args__ = (
        # One provider account signs in as exactly one Myntos user.
        UniqueConstraint("provider", "subject", name="uq_user_identity_provider"),
        # And one Myntos user links at most one account per provider.
        UniqueConstraint("user_id", "provider", name="uq_user_identity_user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    provider: Mapped[IdentityProvider] = mapped_column(_provider_type())
    # The provider's stable subject identifier (Google's ``sub``), never the
    # email address, which a Workspace administrator can reassign to a
    # different person while ``sub`` stays put. For BankID it is the broker's
    # pseudonym, which Idura documents as stable *per tenant*: moving to another
    # tenant (or another broker) gives every person a new one, and every link
    # has to be made again.
    subject: Mapped[str] = mapped_column(String(255))
    # Only for display and support ("you signed up with this address"). Never
    # used to find the account; that is what ``subject`` is for. Always NULL for
    # BankID, which has no address to give.
    email_at_provider: Mapped[str | None] = mapped_column(String(EMAIL_LENGTH))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship(back_populates="identities")


class UserGovernmentIdentity(Base):
    """Who a Myntos account belongs to, as ID-porten has asserted it.

    :class:`UserIdentity` answers "which Google account signs in here".  This
    answers a different and heavier question: which *person*, in the state's
    sense, has proved they are behind this account. It is written by the
    ID-porten callback in :mod:`myntos.api.v1.skatt` and by nothing else.

    Four decisions.

    **Separate from :class:`GovernmentLoginAttempt`, which already holds a pid.**
    That row is an authorization: minutes old, single-use, and worthless the
    moment its token expires. This one is a fact about the account that should
    outlive every login. That is the difference between "somebody is filing
    right now" and "this account is Kari". Folding them together would mean the link
    vanishing an hour after it was made, which is exactly when it starts being
    useful.

    **The fødselsnummer is stored, not hashed.** It is what Altinn and
    Skatteetaten identify a submitter by, so a hash would have to be un-hashed
    to be used, which is not a thing. It is never served over the API to anyone
    but its owner, and never at all in a member listing: colleagues see the
    *name* and the fact of a link, which is all the interface needs.

    **``pid`` is not globally unique.** One person legitimately holds two
    accounts (a personal one and one at a client's), and a unique constraint
    would turn the second person's login into a database error at the worst
    possible moment. What is unique is ``user_id``: an account has one person
    behind it.

    **The link is replaced, not appended to.** If a different person completes
    ID-porten on the same account, the row now names them, because the only
    claim it makes is who most recently proved themselves here. ``linked_at``
    keeps the first time it happened; ``verified_at`` moves each login.
    """

    __tablename__ = "user_government_identity"
    __table_args__ = (UniqueConstraint("user_id", name="uq_user_government_identity_user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    # Legacy column kept nullable for backward schema compatibility; new links
    # do not persist plaintext fødselsnummer permanently.
    pid: Mapped[str | None] = mapped_column(String(11), nullable=True)
    # The person's name as ID-porten gives it, which is Folkeregisteret's. NULL
    # when the deployment does not request the ``profile`` scope, and that has
    # to stay a supported state: the scope is granted per client, so a name is
    # something a deployment may simply not have. Everything that reads this
    # falls back to the name on the account.
    full_name: Mapped[str | None] = mapped_column(String(255))
    # The assurance level the linking login reached. Recorded for the same
    # reason the attempt records it: it is the evidence of how well this is
    # known, not a detail of how it was obtained.
    acr: Mapped[str | None] = mapped_column(String(64))
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    user: Mapped[User] = relationship(back_populates="government_identity")

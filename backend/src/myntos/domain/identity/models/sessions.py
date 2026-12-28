"""Sessions, email tokens, OIDC/ID-porten login attempts, and idempotency records."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.identity.models.enums import (
    EMAIL_LENGTH,
    TOKEN_HASH_LENGTH,
    EmailTokenPurpose,
    IdentityProvider,
    OAuthIntent,
    _intent_type,
    _provider_type,
    _purpose_type,
)

if TYPE_CHECKING:
    from myntos.domain.identity.models.users import User


class UserEmailToken(Base):
    """A single-use link mailed to a person's own address.

    Shaped like :class:`OrganizationInvitation` on purpose: 256 random bits,
    handed out once inside a message, stored here only as a SHA-256 digest, with
    a deadline and a stamp when it is spent. A database dump therefore holds no
    link anybody could follow, which matters more here than for an invitation,
    because a reset link is a password.

    Three decisions.

    **``email`` is stored, though ``user_id`` already points at an address.** A
    link proves that whoever holds it could read the inbox it was sent to, not
    the inbox the account names today. If the two ever differ, the link proves
    nothing about the current one and is refused rather than read generously.

    **Spent and superseded are the same stamp.** Asking for a new link kills the
    earlier ones of the same purpose by stamping ``consumed_at``, so the newest
    message in an inbox is the only one that works. A person holding two reset
    mails should never have to work out which.

    **Rows are kept after use**, and that is what the per-account mail cap counts
    (``account_mail_max_per_hour``): the number of links of one kind made for one
    account in the last hour. Nothing prunes them yet, the same housekeeping debt
    :class:`OAuthLoginAttempt` records; an expired row can never be redeemed.
    """

    __tablename__ = "user_email_token"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_user_email_token_token_hash"),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
        CheckConstraint(
            "purpose IN ("
            "'verify_email', 'reset_password', 'switch_to_password', "
            "'bankid_notice', 'release_unconfirmed_email', 'change_email'"
            ")",
            name="purpose_valid",
        ),
        # The rate cap's query: one account, one purpose, newest first.
        Index("ix_user_email_token_user_purpose", "user_id", "purpose", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    purpose: Mapped[EmailTokenPurpose] = mapped_column(_purpose_type())
    # The account's email address at the time the link was minted; see the class docstring.
    email: Mapped[str] = mapped_column(String(EMAIL_LENGTH))
    # Target email address for ``change_email`` tokens; NULL for all other purposes.
    new_email: Mapped[str | None] = mapped_column(String(EMAIL_LENGTH), nullable=True)
    token_hash: Mapped[str] = mapped_column(String(TOKEN_HASH_LENGTH))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Redeemed, or made worthless by a newer link of the same purpose.
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UserSession(Base):
    """One signed-in browser (or API client).

    Two independent deadlines, because they answer different questions:
    ``expires_at`` caps how long a session may live at all, and
    ``last_seen_at`` plus the configured idle timeout caps how long an
    unattended one stays usable. A bookkeeping session can post entries and
    read salary figures, so neither cap alone is enough.
    """

    __tablename__ = "user_session"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_user_session_token_hash"),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    # SHA-256 of the token the client holds. The token itself is never stored,
    # so the database cannot be replayed as a set of live credentials.
    token_hash: Mapped[str] = mapped_column(String(TOKEN_HASH_LENGTH))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Set on logout and on "sign out everywhere". Rows are kept rather than
    # deleted: "when was I logged out, and from where" is a question users and
    # auditors ask after an incident.
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Session audit trail. Both are personal data under GDPR, kept only for
    # the security purpose of letting a user recognise their own sessions;
    # they are deleted with the account.
    user_agent: Mapped[str | None] = mapped_column(String(255))
    ip_address: Mapped[str | None] = mapped_column(String(45))  # fits IPv6
    # How this session was authenticated (e.g. "password", "password_totp",
    # "passkey", "bankid", "google", "microsoft", "apple") and when strong
    # multi-factor authentication was verified for this session. Mandatory
    # company 2FA checks require ``mfa_verified_at`` rather than merely checking
    # whether the user owns a passkey/TOTP device.
    auth_method: Mapped[str | None] = mapped_column(String(32), nullable=True)
    mfa_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped[User] = relationship(back_populates="sessions")


class OAuthLoginAttempt(Base):
    """An in-flight OpenID Connect authorization-code flow.

    The ``state``, ``nonce`` and PKCE verifier have to survive the redirect to
    the provider and come back matched, and a restart or a deploy can land
    between the two (``./update.sh`` restarts the unit), so the flow's
    short-lived state lives in PostgreSQL like everything else, not in process
    memory. Rows are single-use: ``consumed_at`` is stamped before the code is
    exchanged, which is what makes a replayed callback URL useless.

    Expired rows are pruned daily by :mod:`myntos.domain.identity.pruning`
    (hooked into ``myntos.main._purge_daily``). Revoked :class:`UserSession`
    rows stay deliberately for their audit value until the account is deleted.
    """

    __tablename__ = "oauth_login_attempt"
    __table_args__ = (
        UniqueConstraint("state", name="uq_oauth_login_attempt_state"),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[IdentityProvider] = mapped_column(_provider_type())
    state: Mapped[str] = mapped_column(String(64))
    nonce: Mapped[str] = mapped_column(String(64))
    # RFC 7636 allows 43 to 128 characters.
    code_verifier: Mapped[str] = mapped_column(String(128))
    # Where to send the browser afterwards. Validated as a site-relative path
    # before it is stored, so a crafted /auth/{provider}/start link cannot turn the
    # callback into an open redirect.
    redirect_to: Mapped[str | None] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # See :class:`OAuthIntent`. Every attempt made before the column existed was
    # a sign-in, which is what its migration backfills.
    intent: Mapped[OAuthIntent] = mapped_column(_intent_type(), default=OAuthIntent.LOGIN)
    # Who started a ``link`` flow; NULL for the other two, which nobody is
    # signed in for yet. The callback refuses unless the session it arrives
    # with belongs to this same account: otherwise somebody could start a link
    # on their own account and hand the provider URL to a victim, whose
    # identity would from then on sign in to the attacker's books.
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="CASCADE"), nullable=True
    )


class PendingProviderSignup(Base):
    """A verified identity with no account yet, waiting for an email address.

    BankID proves who somebody is and says nothing about how to reach them, and
    an account needs an address: invitations are addressed to one, and the
    reset link is what answers somebody squatting one. So a BankID signup is two
    steps with the person's own typing in between. The broker answers, this row
    holds the answer, and
    :func:`~myntos.domain.identity.provider_signup.complete_signup` turns it
    into an account once an address is given.

    Shaped like :class:`UserEmailToken`: 256 random bits handed to the browser
    once, stored here only as a SHA-256 digest, with a deadline. Unlike that
    table, rows are **deleted** when used, and expired ones are swept whenever
    another is written: this one holds a person's name and their pseudonym at
    the broker, for somebody who may never come back, and there is no audit
    question it answers afterwards.
    """

    __tablename__ = "pending_provider_signup"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_pending_provider_signup_token_hash"),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[IdentityProvider] = mapped_column(_provider_type())
    subject: Mapped[str] = mapped_column(String(255))
    # The name the provider asserted, which becomes the account's name. Not
    # editable on the way: that it came from BankID is the point.
    full_name: Mapped[str] = mapped_column(String(255))
    token_hash: Mapped[str] = mapped_column(String(TOKEN_HASH_LENGTH))
    # Carried over from the attempt, so somebody who came from an invitation
    # goes back to it once the account exists.
    redirect_to: Mapped[str | None] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class GovernmentLoginAttempt(Base):
    """An in-flight ID-porten login, and the token it produces.

    Deliberately **not** :class:`OAuthLoginAttempt`, though the OIDC mechanics
    are the same. That table signs somebody *into Myntos*; this one records a
    person who is already signed in proving to *Skatteetaten* who they are. One
    table for both would mean a government callback could complete a sign-in, or
    a sign-in callback could authorize a filing - and the distinction is the
    whole point: a Myntos session is never evidence of anything to Skatteetaten.

    The row carries the flow's state on the way out and the sealed token on the
    way back, because they share one short lifetime and one owner. ``user_id``
    is stamped at the start: the person who began the login is the only one who
    may finish it, so a leaked callback URL cannot attach a government identity
    to somebody else's account.

    ``sealed_token`` is Fernet ciphertext - see :mod:`myntos.auth.idporten.vault`
    for why it is encrypted rather than stored plainly, and why a missing key
    disables the feature instead of downgrading it.

    Expired rows (past ``expires_at`` and either without a live unspent
    ``token_expires_at`` or already spent) are pruned daily by
    :mod:`myntos.domain.identity.pruning`, so government identifiers and sealed
    tokens do not accumulate past use.
    """

    __tablename__ = "government_login_attempt"
    __table_args__ = (
        UniqueConstraint("state", name="uq_government_login_attempt_state"),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    state: Mapped[str] = mapped_column(String(64))
    nonce: Mapped[str] = mapped_column(String(64))
    # RFC 7636 allows 43 to 128 characters.
    code_verifier: Mapped[str] = mapped_column(String(128))
    # Site-relative, validated before storing, for the same open-redirect
    # reason as the sign-in flow.
    redirect_to: Mapped[str | None] = mapped_column(String(512))
    # Space-separated ID-porten scopes requested when this attempt was started.
    # NULL on rows written before purpose-scoped logins existed.
    requested_scope: Mapped[str | None] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    # When the *attempt* stops being completable. Minutes.
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # --- Filled in by the callback, once the person has authenticated --------

    sealed_token: Mapped[bytes | None] = mapped_column(LargeBinary)
    # ID-porten's own expiry for the access token. Never extended locally: a
    # token kept past it cannot do anything, so keeping it is pure liability.
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Legacy plaintext pid column (kept NULL for all new rows; use sealed_pid).
    pid: Mapped[str | None] = mapped_column(String(11))
    # Fernet-encrypted fødselsnummer from ID-porten's ``pid`` claim, sealed
    # under GOVERNMENT_TOKEN_KEY alongside ``sealed_token``.
    sealed_pid: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    # Level of assurance actually reached. Recorded rather than assumed: it is
    # what evidences that the submission met Skatteetaten's requirement.
    acr: Mapped[str | None] = mapped_column(String(64))
    # Space-separated scopes ID-porten actually granted (or ``requested_scope``
    # if the token response omitted ``scope``). Checked against each endpoint's
    # required purpose scopes so a narrow login cannot satisfy filing routes.
    # NULL on legacy rows written before purpose scoping (treated as full-scope).
    granted_scope: Mapped[str | None] = mapped_column(String(512))
    # Stamped when the token has been used for a submission, so a second one
    # cannot ride on the same authorization.
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class IdempotencyRecord(Base):
    """Saved outcome of an idempotent state-changing HTTP request (``Idempotency-Key``).

    Scoped strictly by ``(actor_key, company_scope, method, path, idempotency_key)`` so
    a key can never replay across companies or callers, while still surviving an agent's
    15-minute access token rotation (``actor_key`` names ``key:<id>`` or ``user:<id>``).
    Rows expire after 24 hours and are swept daily by ``_purge_daily``.
    """

    __tablename__ = "idempotency_record"
    __table_args__ = (
        UniqueConstraint(
            "actor_key",
            "company_scope",
            "method",
            "path",
            "idempotency_key",
            name="uq_idempotency_scope_key",
        ),
        CheckConstraint("state IN ('in_progress', 'completed')", name="state_valid"),
        Index("ix_idempotency_record_expires_at", "expires_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    actor_key: Mapped[str] = mapped_column(String(64))
    # Company id when the caller or path names a company, else 0.
    company_scope: Mapped[int] = mapped_column(Integer, default=0)
    method: Mapped[str] = mapped_column(String(10))
    path: Mapped[str] = mapped_column(String(512))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(16), default="in_progress")
    status_code: Mapped[int | None] = mapped_column(Integer)
    content_type: Mapped[str | None] = mapped_column(String(128))
    location: Mapped[str | None] = mapped_column(String(512))
    response_body: Mapped[bytes | None] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

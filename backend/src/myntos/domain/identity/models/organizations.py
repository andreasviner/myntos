"""Organizations, account memberships, per-company memberships, and invitations."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.identity.models.enums import (
    EMAIL_LENGTH,
    TOKEN_HASH_LENGTH,
    OrganizationRole,
    _role_type,
)

if TYPE_CHECKING:
    from myntos.domain.identity.models.users import User


class Organization(Base):
    """A Myntos account: whose companies these are, and nothing else.

    It used to be the tenant, in the full sense: membership, billing and access
    all hung off it, and a colleague invited to the account could open every set
    of books under it. That collapsed two different questions into one row, and
    it showed. A regnskapsfører cannot say "help me with this client only", and
    an account named after its first company (which Myntos used to do) printed
    beside a *different* company's figures is indistinguishable from a leak.

    So this row now answers exactly two questions: which companies were set up
    together, and who may add another one. What a person may open is
    :class:`CompanyMembership`; what it costs is ``plan`` on the company.

    Nothing displays its ``name``. It is kept because it is what signup made and
    what invitations are cascaded by, and because a nameless row is harder to
    talk about in a support conversation than a named one.
    """

    __tablename__ = "organization"
    __table_args__ = (UniqueConstraint("slug", name="uq_organization_slug"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    # URL-safe handle, derived from the name on creation. Stable even when the
    # display name changes, so it can appear in links.
    slug: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    # True while ``name`` is one Myntos invented at signup ("Ola Nordmann
    # (privat)") rather than one a person chose. It cannot be recomputed later
    # (the user may since have changed their own name), so it is stored. Anything
    # that learns a better name may take a placeholder over; a name someone
    # actually typed is never overwritten. Nothing takes one over any more: see
    # the note in myntos.domain.identity.service where
    # ``adopt_name_if_placeholder`` used to be.
    name_is_placeholder: Mapped[bool] = mapped_column(Boolean, default=False)
    # No ``plan`` here. What a subscription is for is a set of books, so it sits
    # on :class:`~myntos.domain.ledger.models.Company`; see migration
    # ``d1a7f2c6b483``. A second copy on the account would be a second answer to
    # "what does this cost", and the day there is billing, one of them would be
    # the one nobody charged from.
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    memberships: Mapped[list[OrganizationMembership]] = relationship(
        back_populates="organization", cascade="all, delete-orphan"
    )
    invitations: Mapped[list[OrganizationInvitation]] = relationship(
        back_populates="organization", cascade="all, delete-orphan"
    )


class OrganizationMembership(Base):
    """A user's role in one organization.

    The row is the authorization record: every organization-scoped endpoint
    resolves it before doing anything, so a missing row is an access denial
    rather than an empty result.
    """

    __tablename__ = "organization_membership"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "user_id", name="uq_organization_membership_organization_id"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organization.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    role: Mapped[OrganizationRole] = mapped_column(_role_type())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    organization: Mapped[Organization] = relationship(back_populates="memberships")
    user: Mapped[User] = relationship(back_populates="memberships")


class CompanyMembership(Base):
    """A person's access to one set of books, and what they may do with it.

    **This is the row that decides who may read and write a company.** Not
    :class:`OrganizationMembership`, which now says only whose account a
    company was set up under.

    Access used to be account-wide: one membership let you into every company
    the account held. That is right for a sole trader with one company and
    wrong for everybody else. A regnskapsfører keeps one company per client, and
    "invite my colleague to help with this client" was not expressible: the
    invitation let them into every client's books at once. Worse, it read as
    though it had not: the invitation form sat under the account, so what it
    actually granted was invisible.

    So access is per company, and the account is the thing that owns companies
    rather than the thing that grants them. One row per person per company,
    carrying its own role, so somebody can be an owner of their own books and a
    viewer of a client's.

    The role type is :class:`OrganizationRole` because the roles and the
    permissions they carry are the same either way; only what they are held
    *over* has changed. Renaming it would touch every call site in the
    application to say nothing new.
    """

    __tablename__ = "company_membership"
    __table_args__ = (
        UniqueConstraint("company_id", "user_id", name="uq_company_membership_company_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    role: Mapped[OrganizationRole] = mapped_column(_role_type())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    # No relationship to Company on purpose: it lives in the ledger models, and
    # every query that needs both joins them explicitly. A relationship here
    # would make the identity models import the ledger's, in the direction that
    # does not already exist.
    user: Mapped[User] = relationship(back_populates="company_memberships")


class OrganizationInvitation(Base):
    """A pending invitation for someone to join one company's books.

    This is how a second, third and fourth person end up with access to a set
    of books. The invitation is addressed to an email address and carries the
    company it is for and the role the invitee will get; only the token's hash
    is stored, so a database leak does not hand out memberships.

    The table is still called ``organization_invitation``, and ``company_id`` is
    nullable, because both are history rather than design: invitations were
    account-wide before access was per company. A row with no company is one
    written under those rules, and it is refused on acceptance rather than
    guessed at, because there is no way to know which of an account's companies
    the sender meant.
    """

    __tablename__ = "organization_invitation"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_organization_invitation_token_hash"),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organization.id", ondelete="CASCADE"))
    # The books being shared. Nullable only for rows that predate per-company
    # access; see the class docstring.
    company_id: Mapped[int | None] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=True
    )
    email: Mapped[str] = mapped_column(String(EMAIL_LENGTH))
    # Who the invitation is addressed to, when the inviter said. Optional
    # because an address is enough to invite somebody, and it is a claim rather
    # than a fact, because the inviter typed it or picked it out of the
    # company's board list in Enhetsregisteret. It buys three things: the email can greet
    # a person by name, the register's role table can show that this board
    # member has been asked, and the person accepting sees the name they were
    # invited under rather than an empty signup form.
    full_name: Mapped[str | None] = mapped_column(String(255))
    role: Mapped[OrganizationRole] = mapped_column(_role_type())
    # Optional payroll Employee row to auto-link when the invitee accepts, and
    # optional target portal ("timelister", "ansatt", "regnskap") so resends
    # preserve the invitation link destination.
    employee_id: Mapped[int | None] = mapped_column(
        ForeignKey("employee.id", ondelete="SET NULL", name="fk_org_inv_employee"),
        nullable=True,
    )
    portal: Mapped[str | None] = mapped_column(String(24), nullable=True)
    token_hash: Mapped[str] = mapped_column(String(TOKEN_HASH_LENGTH))
    # SET NULL rather than CASCADE: deleting the admin who sent an invitation
    # must not silently delete the audit record of it having been sent.
    invited_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )

    organization: Mapped[Organization] = relationship(back_populates="invitations")
    # Read-only: the row that owns this relationship is ``invited_by_user_id``,
    # which is SET NULL rather than CASCADE, so the inviter may be gone. Loaded
    # so the pending-invitation list can say who sent each one without a query
    # per row.
    invited_by: Mapped[User | None] = relationship(foreign_keys=[invited_by_user_id])

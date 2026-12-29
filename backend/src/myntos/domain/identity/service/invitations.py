"""Company invitations: issue, resend, list, revoke, describe, and accept."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.auth.tokens import generate_token, hash_token
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.domain.identity import access
from myntos.domain.identity.errors import (
    AccountDisabledError,
    InvalidInvitationError,
    InvitationEmailMismatchError,
    InvitationNotFoundError,
    NotAMemberError,
    PermissionDeniedError,
)
from myntos.domain.identity.models import (
    CompanyMembership,
    OrganizationInvitation,
    OrganizationRole,
    User,
)
from myntos.domain.identity.service.common import (
    _clean_name,
    is_bankid_account,
    is_valid_pg_int32,
    normalise_email,
    validate_email_address,
)
from myntos.domain.identity.service.organizations import grant_company_access
from myntos.domain.ledger.errors import CompanyNotFoundError

# The ledger's *models* only, never its service: access to a set of books is an
# identity question about a company, so this module has to name the table. The
# dependency runs one way (ledger.service reads identity.models, and
# ledger.models imports neither) so naming it here closes no loop.
from myntos.domain.ledger.models import Company
from myntos.domain.lonn.models import Employee


async def _reload_active_actor(
    db: AsyncSession, *, membership_id: int, company_id: int
) -> CompanyMembership:
    """Reload ``actor``'s company membership and verify their account is still active."""
    row = (
        await db.execute(
            select(CompanyMembership, User.is_active, User.deleted_at)
            .join(User, User.id == CompanyMembership.user_id)
            .where(
                CompanyMembership.id == membership_id,
                CompanyMembership.company_id == company_id,
            )
            .execution_options(populate_existing=True)
        )
    ).first()
    if row is None:
        raise NotAMemberError(f"no membership in company {company_id}")
    locked_actor, is_active, deleted_at = row
    if not is_active or deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    return cast(CompanyMembership, locked_actor)


async def invite_member(
    db: AsyncSession,
    *,
    company: Company,
    actor: CompanyMembership,
    email: str,
    role: OrganizationRole,
    full_name: str | None = None,
    employee_id: int | None = None,
    portal: str | None = None,
    portal_only: bool = False,
) -> tuple[OrganizationInvitation, str]:
    """Invite an address to one company's books or employee portals.

    The plaintext token is returned exactly once, to be put in a link. Only its
    hash is stored, so it cannot be recovered afterwards: a lost invitation is
    re-sent (:func:`resend_invitation`), never looked up.

    ``full_name`` is who the inviter says this is. It is a label, never a check:
    the invitation is still addressed to the *address*, and acceptance still
    requires signing in as it. What the name buys is a message that greets a
    person and a register role list that can show they have been asked.

    ``employee_id``, when supplied, must belong to ``company.id`` and is linked
    to the accepting user account automatically on acceptance if still unlinked.
    ``portal`` records the intended landing app (``timelister``, ``ansatt``, or
    ``regnskap``) so resends preserve the portal URL. When ``portal_only`` is
    True (separated employee/timesheet portal origins), only ``EMPLOYEE``
    invitations may be issued or superseded.

    The invitation is for **one company**, and the account that owns it is
    recorded alongside only so the row goes away with the account. Inviting a
    colleague to one client's books used to hand them every client's at once,
    which is not something anybody would have asked for out loud.
    """
    locked_company = await db.scalar(
        select(Company)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    locked_actor = await _reload_active_actor(
        db, membership_id=actor.id, company_id=locked_company.id
    )
    access.require_permission(locked_actor.role, access.Permission.MEMBER_MANAGE)
    access.require_can_grant_role(locked_actor.role, role)
    if portal_only and role is not OrganizationRole.EMPLOYEE:
        raise PermissionDeniedError(
            "fra ansatt- eller timelisteportalen kan du bare invitere med rollen Ansatt. "
            "Inviter andre roller under Innstillinger og Tilgang i Myntos."
        )
    normalised = validate_email_address(email)

    validated_employee_id: int | None = None
    if employee_id is not None:
        if not is_valid_pg_int32(employee_id):
            raise InvalidInvitationError("finner ikke den valgte ansatte i dette selskapet")
        emp = await db.scalar(
            select(Employee).where(
                Employee.id == employee_id,
                Employee.company_id == locked_company.id,
            )
        )
        if emp is None:
            raise InvalidInvitationError("finner ikke den valgte ansatte i dette selskapet")
        if emp.user_id is not None:
            raise InvalidInvitationError("denne ansattprofilen er allerede koblet til en bruker")
        validated_employee_id = emp.id
        if full_name is None or not full_name.strip():
            full_name = emp.full_name

    clean_portal: str | None = None
    if portal is not None:
        if portal not in {"regnskap", "timelister", "ansatt"}:
            raise InvalidInvitationError("ugyldig portalvalg for invitasjonen")
        clean_portal = portal
    elif role is OrganizationRole.EMPLOYEE:
        clean_portal = "timelister"

    already_member = await db.scalar(
        select(CompanyMembership.id)
        .join(User, User.id == CompanyMembership.user_id)
        .where(
            CompanyMembership.company_id == locked_company.id,
            User.email == normalised,
        )
    )
    if already_member is not None:
        raise InvalidInvitationError("denne e-postadressen har allerede tilgang til selskapet")

    # Re-inviting replaces the pending invitation rather than adding a second
    # one, so an address always has at most one live token per company. Enforce
    # the same privilege and portal boundaries on every superseded row first so
    # an admin or portal origin can never silently destroy a pending owner
    # (or non-employee) invitation.
    pending = list(
        await db.scalars(
            select(OrganizationInvitation).where(
                OrganizationInvitation.company_id == locked_company.id,
                OrganizationInvitation.email == normalised,
                OrganizationInvitation.accepted_at.is_(None),
            )
        )
    )
    for superseded in pending:
        access.require_can_grant_role(locked_actor.role, superseded.role)
        if portal_only and superseded.role is not OrganizationRole.EMPLOYEE:
            raise PermissionDeniedError(
                "fra ansatt- eller timelisteportalen kan du bare administrere invitasjoner "
                "med rollen Ansatt. Administrer andre roller under Innstillinger og Tilgang "
                "i Myntos."
            )
    for superseded in pending:
        await db.delete(superseded)

    token = generate_token()
    now = utc_now()
    invitation = OrganizationInvitation(
        organization_id=locked_company.organization_id,
        company_id=locked_company.id,
        email=normalised,
        full_name=_clean_name(full_name),
        role=role,
        employee_id=validated_employee_id,
        portal=clean_portal,
        token_hash=hash_token(token),
        invited_by_user_id=locked_actor.user_id,
        created_at=now,
        expires_at=now + timedelta(days=get_settings().invitation_lifetime_days),
    )
    db.add(invitation)
    await db.flush()
    return invitation, token


async def resend_invitation(
    db: AsyncSession,
    *,
    company_id: int,
    invitation_id: int,
    actor: CompanyMembership,
    portal_only: bool = False,
) -> tuple[OrganizationInvitation, str]:
    """Issue a new token for a pending invitation, and return it.

    The one thing that could not be done before: only the token's hash is
    stored, so an invitation whose email bounced, went to spam or was deleted
    unread could not be sent again: it had to be revoked and the address
    retyped, which loses the role, the name and who sent it.

    A **new** token, not the old one, because the old one is unrecoverable by
    design. That has a consequence worth stating: the previous link stops
    working the moment this is called, and the message says so. The expiry is
    extended too, because an invitation being re-sent is one somebody still
    wants honoured, and handing out a link that expires tomorrow would be a
    formality.
    """
    locked_company = await db.scalar(
        select(Company)
        .where(Company.id == company_id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    locked_actor = await _reload_active_actor(db, membership_id=actor.id, company_id=company_id)
    access.require_permission(locked_actor.role, access.Permission.MEMBER_MANAGE)
    if not is_valid_pg_int32(invitation_id):
        raise InvitationNotFoundError("invitasjonen finnes ikke")
    invitation = await db.scalar(
        select(OrganizationInvitation)
        .where(
            OrganizationInvitation.id == invitation_id,
            OrganizationInvitation.company_id == company_id,
            OrganizationInvitation.accepted_at.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if invitation is None:
        raise InvitationNotFoundError("invitasjonen finnes ikke")
    # Match invite_member's privilege boundary: an admin must never be able to
    # rotate and retrieve a pending owner invitation token (which would allow
    # privilege escalation to owner).
    access.require_can_grant_role(locked_actor.role, invitation.role)
    if portal_only and invitation.role is not OrganizationRole.EMPLOYEE:
        raise PermissionDeniedError(
            "fra ansatt- eller timelisteportalen kan du bare administrere invitasjoner "
            "med rollen Ansatt. Administrer andre roller under Innstillinger og Tilgang i Myntos."
        )
    already_member = await db.scalar(
        select(CompanyMembership.id)
        .join(User, User.id == CompanyMembership.user_id)
        .where(
            CompanyMembership.company_id == company_id,
            User.email == normalise_email(invitation.email),
        )
    )
    if already_member is not None:
        raise InvalidInvitationError("denne e-postadressen har allerede tilgang til selskapet")

    token = generate_token()
    now = utc_now()
    invitation.token_hash = hash_token(token)
    invitation.expires_at = now + timedelta(days=get_settings().invitation_lifetime_days)
    # Whoever pressed the button owns the message that goes out, and the
    # address it names to ask. Leaving the original inviter on it would send a
    # puzzled question to somebody who did nothing today.
    invitation.invited_by_user_id = locked_actor.user_id
    await db.flush()
    return invitation, token


async def list_invitations(
    db: AsyncSession, company_id: int, *, pending_only: bool = True
) -> list[OrganizationInvitation]:
    statement = (
        select(OrganizationInvitation)
        .where(OrganizationInvitation.company_id == company_id)
        # Who sent each one. A pending invitation nobody recognises is a
        # question an administrator cannot answer, and it is one join.
        .options(selectinload(OrganizationInvitation.invited_by))
    )
    if pending_only:
        statement = statement.where(OrganizationInvitation.accepted_at.is_(None))
    result = await db.scalars(statement.order_by(OrganizationInvitation.id))
    return list(result)


async def revoke_invitation(
    db: AsyncSession,
    *,
    company_id: int,
    invitation_id: int,
    actor: CompanyMembership | None = None,
    portal_only: bool = False,
) -> None:
    locked_company = await db.scalar(
        select(Company)
        .where(Company.id == company_id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    locked_actor: CompanyMembership | None = None
    if actor is not None:
        locked_actor = await _reload_active_actor(db, membership_id=actor.id, company_id=company_id)
        access.require_permission(locked_actor.role, access.Permission.MEMBER_MANAGE)
    if not is_valid_pg_int32(invitation_id):
        raise InvitationNotFoundError("invitasjonen finnes ikke")
    invitation = await db.scalar(
        select(OrganizationInvitation)
        .where(
            OrganizationInvitation.id == invitation_id,
            OrganizationInvitation.company_id == company_id,
            OrganizationInvitation.accepted_at.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if invitation is None:
        raise InvitationNotFoundError("invitasjonen finnes ikke")
    if locked_actor is not None:
        # Admins may not withdraw a pending owner invitation they could not grant.
        access.require_can_grant_role(locked_actor.role, invitation.role)
    if portal_only and invitation.role is not OrganizationRole.EMPLOYEE:
        raise PermissionDeniedError(
            "fra ansatt- eller timelisteportalen kan du bare administrere invitasjoner "
            "med rollen Ansatt. Administrer andre roller under Innstillinger og Tilgang i Myntos."
        )
    await db.delete(invitation)
    await db.flush()


@dataclass(frozen=True, slots=True)
class InvitationDescription:
    """What an invitation says about itself, before anyone has signed in.

    The welcome page needs this: a person following a link out of their inbox
    should see who invited them and into what *before* being asked to create an
    account, or the first thing Myntos ever says to them is a login form.

    Everything here is already in the invitation email, which the reader has in
    front of them, so the token buys no information it did not already carry.
    That is what makes it safe to answer without a session.
    """

    company_name: str
    email: str
    role: OrganizationRole
    expires_at: datetime
    # None when the inviter has since deleted their account: the invitation
    # survives them (invited_by_user_id is SET NULL), and it is still valid.
    inviter_name: str | None
    # Who the inviter addressed it to, when they said. The welcome page offers
    # it as the name on the account being created, so somebody invited by name
    # does not retype it.
    full_name: str | None = None


async def _inviter_can_still_grant(db: AsyncSession, invitation: OrganizationInvitation) -> bool:
    """Verify the inviter still holds an active membership able to grant ``invitation.role``.

    Defense-in-depth alongside revoking pending invitations in ``remove_member``
    and ``change_member_role``: even if a pending row survived removal or
    demotion of its sender, it can no longer be looked up or accepted.
    ``invited_by_user_id is None`` is permitted because GDPR account erasure
    deliberately clears the sender FK on already-issued company invitations
    (docs/gdpr.md).
    """
    if invitation.invited_by_user_id is None:
        return True
    if invitation.company_id is None:
        return False
    inviter_membership = await db.scalar(
        select(CompanyMembership)
        .join(User, User.id == CompanyMembership.user_id)
        .where(
            CompanyMembership.company_id == invitation.company_id,
            CompanyMembership.user_id == invitation.invited_by_user_id,
            User.is_active.is_(True),
            User.deleted_at.is_(None),
        )
    )
    if inviter_membership is None:
        return False
    try:
        access.require_can_grant_role(inviter_membership.role, invitation.role)
    except PermissionDeniedError:
        return False
    return True


async def describe_invitation(db: AsyncSession, *, token: str) -> InvitationDescription:
    """Describe a live invitation, or refuse.

    One refusal for every unusable token (unknown, spent, expired), and
    deliberately so. Distinguishing them would tell a stranger holding a guessed
    token that they had guessed a real one.
    """
    invitation = await db.scalar(
        select(OrganizationInvitation).where(OrganizationInvitation.token_hash == hash_token(token))
    )
    if (
        invitation is None
        or invitation.accepted_at is not None
        or as_utc(invitation.expires_at) <= utc_now()
        # An invitation from before access was per company names no books, so
        # there is nothing truthful to put on the welcome page. Refused with the
        # same words as every other unusable token.
        or invitation.company_id is None
        or not await _inviter_can_still_grant(db, invitation)
    ):
        raise InvalidInvitationError("invitasjonen er ugyldig eller utløpt")

    inviter_name: str | None = None
    if invitation.invited_by_user_id is not None:
        inviter_name = await db.scalar(
            select(User.full_name).where(User.id == invitation.invited_by_user_id)
        )

    company_name = await db.scalar(
        select(Company.name).where(
            Company.id == invitation.company_id,
            Company.closed_at.is_(None),
        )
    )
    if company_name is None:
        # The books were deleted while the invitation was in flight.
        raise InvalidInvitationError("invitasjonen er ugyldig eller utløpt")

    return InvitationDescription(
        company_name=company_name,
        email=invitation.email,
        role=invitation.role,
        expires_at=as_utc(invitation.expires_at),
        inviter_name=inviter_name or None,
        full_name=invitation.full_name,
    )


async def invitation_matches_email(
    db: AsyncSession,
    *,
    token: str,
    email: str,
) -> bool:
    """Return True iff ``token`` names a live pending invitation for ``email``.

    Used by ``POST /auth/register`` to recognise invited signups that already
    hold a single-use cryptographic token issued by a company admin for this
    exact address, without consuming the token or leaking why a token failed.
    """
    cleaned_token = token.strip()
    cleaned_email = normalise_email(email)
    if not cleaned_token or not cleaned_email:
        return False
    invitation = await db.scalar(
        select(OrganizationInvitation)
        .join(Company, Company.id == OrganizationInvitation.company_id)
        .where(
            OrganizationInvitation.token_hash == hash_token(cleaned_token),
            Company.closed_at.is_(None),
        )
    )
    if (
        invitation is None
        or invitation.accepted_at is not None
        or as_utc(invitation.expires_at) <= utc_now()
        or not await _inviter_can_still_grant(db, invitation)
    ):
        return False
    # Plain normalized string comparison: email is not a secret, and
    # secrets.compare_digest rejects non-ASCII strings (æ, ø, å) with TypeError.
    return normalise_email(invitation.email) == cleaned_email


async def accept_invitation(
    db: AsyncSession,
    *,
    token: str,
    user: User,
    require_verified_email: bool = False,
) -> CompanyMembership:
    """Turn an invitation token into access to one company for ``user``.

    The signed-in account's email must equal the invited address. An invitation
    is addressed to a person at an address; honouring a forwarded one for
    whoever happens to be logged in would make it a bearer credential for
    reaching somebody's books, which is not what the sender agreed to.

    What it grants is access to the invited company and **nothing else**: no
    membership of the account, so the invitee cannot set up further companies
    under somebody else's name, and no sight of the account's other clients.
    """
    digest = hash_token(token)
    invitation = await db.scalar(
        select(OrganizationInvitation).where(OrganizationInvitation.token_hash == digest)
    )
    now = utc_now()
    if (
        invitation is None
        or invitation.accepted_at is not None
        or as_utc(invitation.expires_at) <= now
        # See describe_invitation: an invitation with no company names nothing
        # to give access to.
        or invitation.company_id is None
    ):
        raise InvalidInvitationError("invitasjonen er ugyldig eller utløpt")

    # Lock User before Company (canonical lock order User -> Company, matching
    # erasure.py) so concurrent email changes, unconfirmed BankID email
    # releases, or account deactivation/erasure cannot race with acceptance.
    locked_user = await db.scalar(
        select(User)
        .where(User.id == user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_user is None or not locked_user.is_active or locked_user.deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")

    locked_company = await db.scalar(
        select(Company)
        .where(Company.id == invitation.company_id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_company is None:
        raise InvalidInvitationError("invitasjonen er ugyldig eller utløpt")

    # Reload under Company FOR UPDATE so concurrent resend/revoke/accept is
    # observed before checking inviter authority or claiming the token.
    now = utc_now()
    invitation = await db.scalar(
        select(OrganizationInvitation)
        .where(
            OrganizationInvitation.id == invitation.id,
            OrganizationInvitation.token_hash == digest,
        )
        .execution_options(populate_existing=True)
    )
    if (
        invitation is None
        or invitation.accepted_at is not None
        or as_utc(invitation.expires_at) <= now
        or invitation.company_id != locked_company.id
    ):
        raise InvalidInvitationError("invitasjonen er ugyldig eller utløpt")

    if not await _inviter_can_still_grant(db, invitation):
        raise InvalidInvitationError(
            "invitasjonen er ikke lenger gyldig fordi avsenderen ikke lenger har tilgang "
            "til å invitere"
        )

    if normalise_email(invitation.email) != normalise_email(locked_user.email):
        raise InvitationEmailMismatchError(
            "invitasjonen er sendt til en annen e-postadresse enn den du er logget inn med"
        )

    if require_verified_email and locked_user.email_verified_at is None:
        privileged = invitation.role in {
            OrganizationRole.OWNER,
            OrganizationRole.ADMIN,
            OrganizationRole.REGNSKAPSFORER,
            OrganizationRole.REVISOR,
        }
        if privileged or await is_bankid_account(db, locked_user.id):
            from myntos.domain.identity.errors import EmailVerificationRequiredError

            raise EmailVerificationRequiredError(
                "bekreft e-postadressen din først (lenken i e-posten fra Myntos) før du tar "
                "imot denne invitasjonen"
            )

    # Atomic conditional UPDATE guarantees a rotated, revoked, expired, or
    # already-accepted invitation can never be claimed twice or crash with 500.
    claimed = await db.execute(
        update(OrganizationInvitation)
        .where(
            OrganizationInvitation.id == invitation.id,
            OrganizationInvitation.token_hash == digest,
            OrganizationInvitation.accepted_at.is_(None),
            OrganizationInvitation.expires_at > now,
        )
        .values(accepted_at=now, accepted_by_user_id=locked_user.id)
        .execution_options(synchronize_session=False)
    )
    if (cast(CursorResult[Any], claimed).rowcount or 0) != 1:
        raise InvalidInvitationError("invitasjonen er ugyldig eller utløpt")
    invitation.accepted_at = now
    invitation.accepted_by_user_id = locked_user.id

    membership = await grant_company_access(
        db, company_id=locked_company.id, user_id=locked_user.id, role=invitation.role
    )

    # Lock CompanyMembership -> Employee in canonical order (matching
    # ``link_employee_user`` and ``remove_member``) so a concurrent admin
    # employee link can never be overwritten or bind one user to two employees.
    await db.scalar(
        select(CompanyMembership.id).where(CompanyMembership.id == membership.id).with_for_update()
    )
    existing_link = await db.scalar(
        select(Employee.id)
        .where(
            Employee.company_id == locked_company.id,
            Employee.user_id == locked_user.id,
        )
        .execution_options(populate_existing=True)
    )
    if existing_link is None:
        target_emp: Employee | None = None
        if invitation.employee_id is not None:
            target_emp = await db.scalar(
                select(Employee)
                .where(
                    Employee.id == invitation.employee_id,
                    Employee.company_id == locked_company.id,
                    Employee.user_id.is_(None),
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        elif invitation.role is OrganizationRole.EMPLOYEE:
            matches = list(
                await db.scalars(
                    select(Employee)
                    .where(
                        Employee.company_id == locked_company.id,
                        Employee.user_id.is_(None),
                        Employee.is_active.is_(True),
                        func.lower(func.trim(Employee.email)) == normalise_email(invitation.email),
                    )
                    .order_by(Employee.id.asc())
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            )
            if len(matches) == 1:
                target_emp = matches[0]
        if target_emp is not None and target_emp.user_id is None:
            await db.execute(
                update(Employee)
                .where(
                    Employee.id == target_emp.id,
                    Employee.company_id == locked_company.id,
                    Employee.user_id.is_(None),
                )
                .values(user_id=locked_user.id, updated_at=now)
                .execution_options(synchronize_session="fetch")
            )
            await db.flush()

    return membership

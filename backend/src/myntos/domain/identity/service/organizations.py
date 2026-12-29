"""Organization lifecycle, account memberships, and per-company book access."""

from __future__ import annotations

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.identity import access
from myntos.domain.identity.errors import (
    AccountDisabledError,
    InvalidFullNameError,
    NotAMemberError,
)
from myntos.domain.identity.models import (
    AgentKey,
    CompanyMembership,
    Organization,
    OrganizationInvitation,
    OrganizationMembership,
    OrganizationRole,
    User,
)
from myntos.domain.identity.service.common import (
    _clean_name,
    _unique_slug,
    is_valid_pg_int32,
    revoke_pending_oauth_codes,
)
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.domain.lonn.models import Employee
from myntos.domain.notifications.models import NotificationCompanyMute
from myntos.domain.timer.models import ActiveClockIn, ProjectMember


def _clean_organization_name(name: str) -> str:
    """Strip C0/C1/DEL control chars (incl. NUL/NEL) and Unicode line breaks from org names.

    Prevents non-auth callers from passing NUL bytes or control characters into
    PostgreSQL ``organization.name`` (``CharacterNotInRepertoireError``) and
    bounds the stored string to the column's 255-character limit.
    """
    cleaned = _clean_name(name)
    if cleaned is None:
        raise InvalidFullNameError("navnet kan ikke inneholde linjeskift eller kontrolltegn")
    return cleaned[:255]


async def create_organization(
    db: AsyncSession,
    *,
    name: str,
    owner: User,
    name_is_placeholder: bool = False,
) -> Organization:
    """Create an organization with ``owner`` as its first owner.

    The membership is created in the same flush as the organization: an
    organization nobody belongs to is invisible to every endpoint and can only
    be cleaned up by hand.

    ``name_is_placeholder`` marks a name Myntos invented rather than one the
    owner chose. Nothing takes a placeholder over any more; see the note further
    down where ``adopt_name_if_placeholder`` used to be.
    """
    cleaned_name = _clean_organization_name(name)
    organization: Organization | None = None
    for _ in range(6):
        candidate = Organization(
            name=cleaned_name,
            slug=await _unique_slug(db, cleaned_name),
            name_is_placeholder=name_is_placeholder,
        )
        try:
            async with db.begin_nested():
                db.add(candidate)
                await db.flush()
            organization = candidate
            break
        except IntegrityError:
            # Concurrent signups with identical names can pick the same base
            # slug; retry with a fresh disambiguated slug inside a savepoint.
            continue
    if organization is None:
        raise RuntimeError("could not find a free organization slug")
    db.add(
        OrganizationMembership(
            organization_id=organization.id,
            user_id=owner.id,
            role=OrganizationRole.OWNER,
        )
    )
    await db.flush()
    return organization


def default_organization_name(full_name: str, email: str) -> str:
    """A placeholder name for the organization created at signup.

    Users who are not accountants do not think of themselves as having an
    "organization", so signup does not insist on a name. The result is always
    stored with ``name_is_placeholder`` set, so the first real name Myntos
    learns can replace it without anyone having to type it twice. Bounded to
    ``Organization.name``'s 255-character limit so long federated/BankID names
    never fail with PostgreSQL right-truncation errors.
    """
    suffix = " (privat)"
    max_stem = 255 - len(suffix)
    raw_stem = _clean_name(full_name) or _clean_name(email.split("@", maxsplit=1)[0]) or "Konto"
    stem = raw_stem[:max_stem].rstrip() or "Konto"
    return f"{stem}{suffix}"


def rename_organization(organization: Organization, name: str) -> None:
    """Give the organization a name a person chose.

    The slug is deliberately left alone: it may already be in circulation in
    links, and a rename is not a good enough reason to break them.
    """
    organization.name = _clean_organization_name(name)
    organization.name_is_placeholder = False


# Here lived adopt_name_if_placeholder, which renamed an organization after the
# first company set up under it whenever the organization was still carrying the
# name signup invented ("Ola Nordmann (privat)").
#
# It is gone, and an account is now never named after one of its companies.
#
# The reason it existed was the header: an orgnr looked up correctly from
# Enhetsregisteret with "Ola Nordmann (privat)" printed beside it read as though
# the lookup had failed. The header has not shown the organization's name for a
# long time (it shows the company being worked on, with the signed-in person
# under it), so the nicety was buying nothing.
#
# What it cost was worse. An account called after one of its companies is
# indistinguishable, on screen, from a company's name having crossed over into
# another company's page, which is the one thing this application must never
# look like. Two pages had already grown workarounds for it (the eyebrow on
# /index.astro and showTittel on /organisasjon/, both of which explain
# themselves by pointing here), and it was still reported as a data leak the
# first time an account held two companies: the account was called "Lindeman
# Technologies" after the first of them, so the Organisasjonen card said one
# company's name while the header said the other's.
#
# A placeholder name is a question the owner can answer in one click on
# /organisasjon/, which is a better answer than a name that is true of something
# else. See migration 20260903_c4d7e81f2a90.


async def list_memberships(db: AsyncSession, user_id: int) -> list[OrganizationMembership]:
    """Every organization the user belongs to, with the organization loaded."""
    result = await db.scalars(
        select(OrganizationMembership)
        .where(OrganizationMembership.user_id == user_id)
        .options(selectinload(OrganizationMembership.organization))
        .order_by(OrganizationMembership.id)
    )
    return list(result)


async def get_membership(
    db: AsyncSession, *, organization_id: int, user_id: int
) -> OrganizationMembership:
    """The user's membership, or :class:`NotAMemberError`.

    Non-membership is reported the same way whether the organization exists or
    not, so the API cannot be used to probe for organization ids.
    """
    if not is_valid_pg_int32(organization_id) or not is_valid_pg_int32(user_id):
        raise NotAMemberError(f"no membership in organization {organization_id}")
    membership = await db.scalar(
        select(OrganizationMembership)
        .where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.user_id == user_id,
        )
        .options(selectinload(OrganizationMembership.organization))
    )
    if membership is None:
        raise NotAMemberError(f"no membership in organization {organization_id}")
    return membership


# --- Who may open one company's books ---------------------------------------------
#
# The account (:class:`OrganizationMembership`, above) says whose companies
# these are and who may add another. Everything below is about a single set of
# books: who can read it, who can write it, and who may invite the next person
# in. See :class:`CompanyMembership`.


async def get_company_membership(
    db: AsyncSession, *, company_id: int, user_id: int
) -> CompanyMembership:
    """The user's access to one company, or :class:`NotAMemberError`.

    Reported the same way whether the company exists or not, so the API cannot
    be used to probe for company ids.
    """
    if not is_valid_pg_int32(company_id) or not is_valid_pg_int32(user_id):
        raise NotAMemberError(f"no membership in company {company_id}")
    membership = await db.scalar(
        select(CompanyMembership).where(
            CompanyMembership.company_id == company_id,
            CompanyMembership.user_id == user_id,
        )
    )
    if membership is None:
        raise NotAMemberError(f"no membership in company {company_id}")
    return membership


async def grant_company_access(
    db: AsyncSession, *, company_id: int, user_id: int, role: OrganizationRole
) -> CompanyMembership:
    """Give ``user_id`` access to one company, or leave the role they have.

    Idempotent on purpose: it is called when a company is created, when an
    invitation is accepted, and from the backfill in migration ``d1a7f2c6b483``.
    An existing role is *not* overwritten, because the row on the table is the
    decision somebody made about this person on these books, and re-running a
    grant is not a decision.
    """
    existing = await db.scalar(
        select(CompanyMembership).where(
            CompanyMembership.company_id == company_id,
            CompanyMembership.user_id == user_id,
        )
    )
    if existing is not None:
        return existing
    membership = CompanyMembership(company_id=company_id, user_id=user_id, role=role)
    try:
        async with db.begin_nested():
            db.add(membership)
            await db.flush()
        return membership
    except IntegrityError:
        found: CompanyMembership | None = await db.scalar(
            select(CompanyMembership).where(
                CompanyMembership.company_id == company_id,
                CompanyMembership.user_id == user_id,
            )
        )
        if found is not None:
            return found
        raise


async def list_company_members(db: AsyncSession, company_id: int) -> list[CompanyMembership]:
    """Everyone with access to one company, with their ID-porten link loaded.

    The link rides along rather than being fetched per row: the member list is
    the page that shows who has confirmed who they are, and one query for the
    whole answer beats one per member.
    """
    result = await db.scalars(
        select(CompanyMembership)
        .where(CompanyMembership.company_id == company_id)
        .options(selectinload(CompanyMembership.user).selectinload(User.government_identity))
        .order_by(CompanyMembership.id)
    )
    return list(result)


async def count_company_owners(
    db: AsyncSession, company_id: int, *, exclude_user_id: int | None = None
) -> int:
    """Count active, non-deleted owners of ``company_id``.

    Excludes deactivated (``is_active=False``) and soft-deleted accounts so an
    active owner can never demote or remove themselves while only deactivated
    owners remain (which would leave the company permanently unrecoverable).
    """
    stmt = (
        select(func.count())
        .select_from(CompanyMembership)
        .join(User, User.id == CompanyMembership.user_id)
        .where(
            CompanyMembership.company_id == company_id,
            CompanyMembership.role == OrganizationRole.OWNER,
            User.is_active.is_(True),
            User.deleted_at.is_(None),
        )
    )
    if exclude_user_id is not None:
        stmt = stmt.where(CompanyMembership.user_id != exclude_user_id)
    total = await db.scalar(stmt)
    return int(total or 0)


async def revoke_invitations_beyond_role(
    db: AsyncSession,
    *,
    company_id: int,
    inviter_user_id: int,
    new_role: OrganizationRole | None,
) -> None:
    """Revoke pending invitations in ``company_id`` that ``inviter_user_id`` may no longer grant.

    When a member is removed (``new_role is None``) or downgraded below
    ``member:manage``, every pending invitation they issued for this company is
    deleted immediately so a removed or demoted administrator cannot return
    through a pre-created backdoor invitation. When an owner is downgraded to
    admin, only pending owner invitations they issued are revoked.
    """
    stmt = delete(OrganizationInvitation).where(
        OrganizationInvitation.company_id == company_id,
        OrganizationInvitation.invited_by_user_id == inviter_user_id,
        OrganizationInvitation.accepted_at.is_(None),
    )
    if new_role is None or not access.has_permission(new_role, access.Permission.MEMBER_MANAGE):
        await db.execute(stmt)
        return
    if new_role is not OrganizationRole.OWNER:
        await db.execute(stmt.where(OrganizationInvitation.role == OrganizationRole.OWNER))


async def _lock_company_and_reload_members(
    db: AsyncSession,
    *,
    actor: CompanyMembership,
    target: CompanyMembership,
) -> tuple[CompanyMembership, CompanyMembership]:
    """Lock the open ``Company`` row and reload ``actor``/``target`` under lock.

    Serializes concurrent role changes and member removals so two owners racing
    to demote or remove themselves/each other can never leave an active company
    with zero owners or act on stale membership roles.
    """
    company_id = target.company_id
    locked_company = await db.scalar(
        select(Company)
        .where(Company.id == company_id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    actor_row = (
        await db.execute(
            select(CompanyMembership, User.is_active, User.deleted_at)
            .join(User, User.id == CompanyMembership.user_id)
            .where(
                CompanyMembership.id == actor.id,
                CompanyMembership.company_id == company_id,
            )
            .execution_options(populate_existing=True)
        )
    ).first()
    if actor_row is None:
        raise NotAMemberError(f"no membership in company {company_id}")
    locked_actor, actor_active, actor_deleted_at = actor_row
    if not actor_active or actor_deleted_at is not None:
        raise AccountDisabledError("kontoen er deaktivert")
    if actor.id == target.id:
        return locked_actor, locked_actor
    locked_target = await db.scalar(
        select(CompanyMembership)
        .where(
            CompanyMembership.id == target.id,
            CompanyMembership.company_id == company_id,
        )
        .execution_options(populate_existing=True)
    )
    if locked_target is None:
        raise NotAMemberError(f"no membership in company {company_id}")
    return locked_actor, locked_target


async def change_member_role(
    db: AsyncSession,
    *,
    actor: CompanyMembership,
    target: CompanyMembership,
    role: OrganizationRole,
) -> CompanyMembership:
    """Change what somebody may do with one company's books.

    Refuses the two changes that would break it: handing out a role the actor
    does not hold themselves, and removing its last owner.
    """
    locked_actor, locked_target = await _lock_company_and_reload_members(
        db, actor=actor, target=target
    )
    access.require_permission(locked_actor.role, access.Permission.MEMBER_MANAGE)
    access.require_can_change_member(locked_actor.role, locked_target.role)
    access.require_can_grant_role(locked_actor.role, role)
    other_active_owners = await count_company_owners(
        db, locked_target.company_id, exclude_user_id=locked_target.user_id
    )
    access.require_owner_remains(
        owner_count=other_active_owners + 1,
        current_role=locked_target.role,
        new_role=role,
    )
    previous_role = locked_target.role
    locked_target.role = role
    await db.flush()
    await revoke_invitations_beyond_role(
        db,
        company_id=locked_target.company_id,
        inviter_user_id=locked_target.user_id,
        new_role=role,
    )
    if previous_role != role:
        # Any role change invalidates pending OAuth authorization codes minted
        # under the previous role's permission set (including transitions such
        # as member -> ansatt or member -> viewer where AGENT_KEY_CREATE stays).
        await revoke_pending_oauth_codes(
            db, locked_target.user_id, company_id=locked_target.company_id
        )
    if not access.has_permission(role, access.Permission.LEDGER_READ):
        # Clear ongoing direct PSD2 and Mottatt-email permissions whenever a
        # member loses books access (e.g. downgraded to ansatt, faktura, or
        # tilbud) so zero-books roles never carry books-only grants and a later
        # promotion never silently reactivates approval bypasses.
        await db.execute(
            update(AgentKey)
            .where(
                AgentKey.company_id == locked_target.company_id,
                AgentKey.user_id == locked_target.user_id,
            )
            .values(psd2_read_allowed=False, mottak_mail_read_allowed=False)
            .execution_options(synchronize_session="fetch")
        )
    from myntos.auth import idempotency

    await idempotency.purge_for_user(
        db, user_id=locked_target.user_id, company_scope=locked_target.company_id
    )
    return locked_target


async def remove_member(
    db: AsyncSession,
    *,
    actor: CompanyMembership,
    target: CompanyMembership,
) -> None:
    """Take away access to one company, or give up your own.

    Giving up your own needs no member-management permission (a viewer must be
    able to walk away) but it is still subject to the last-owner rule: books
    nobody owns can be neither billed nor shared, and no endpoint may create
    that state.
    """
    locked_actor, locked_target = await _lock_company_and_reload_members(
        db, actor=actor, target=target
    )
    if locked_actor.id != locked_target.id:
        access.require_permission(locked_actor.role, access.Permission.MEMBER_MANAGE)
        access.require_can_change_member(locked_actor.role, locked_target.role)
    other_active_owners = await count_company_owners(
        db, locked_target.company_id, exclude_user_id=locked_target.user_id
    )
    access.require_owner_remains(
        owner_count=other_active_owners + 1,
        current_role=locked_target.role,
        new_role=None,
    )
    company_id = locked_target.company_id
    target_user_id = locked_target.user_id
    await revoke_invitations_beyond_role(
        db,
        company_id=company_id,
        inviter_user_id=target_user_id,
        new_role=None,
    )
    await revoke_pending_oauth_codes(db, target_user_id, company_id=company_id)
    from myntos.auth import idempotency

    await idempotency.purge_for_user(db, user_id=target_user_id, company_scope=company_id)
    # Delete the CompanyMembership row first (locking CompanyMembership before
    # Employee, matching ``link_employee_user``'s canonical lock order) so a
    # concurrent link call cannot re-bind the removed user or AB-BA deadlock.
    await db.delete(locked_target)
    await db.flush()
    await db.execute(
        update(Employee)
        .where(Employee.company_id == company_id, Employee.user_id == target_user_id)
        .values(user_id=None, updated_at=utc_now())
        .execution_options(synchronize_session="fetch")
    )
    await db.execute(
        delete(ProjectMember)
        .where(ProjectMember.company_id == company_id, ProjectMember.user_id == target_user_id)
        .execution_options(synchronize_session="fetch")
    )
    await db.execute(
        delete(ActiveClockIn)
        .where(ActiveClockIn.company_id == company_id, ActiveClockIn.user_id == target_user_id)
        .execution_options(synchronize_session="fetch")
    )
    await db.execute(
        delete(NotificationCompanyMute)
        .where(
            NotificationCompanyMute.company_id == company_id,
            NotificationCompanyMute.user_id == target_user_id,
        )
        .execution_options(synchronize_session="fetch")
    )
    await db.flush()

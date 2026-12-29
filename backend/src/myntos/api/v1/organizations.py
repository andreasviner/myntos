"""The account: whose companies these are, and who may add another.

An **organisasjon** is the account a person signs up for. It owns the companies
set up under it and nothing else that anybody looks at: who may open one
company's books, who is invited to it and what it costs all live on the company
now (:mod:`myntos.api.v1.members`, and ``plan`` on the company itself).

That is a narrower job than this module used to have, and the reason is worth
keeping. An account named after its first company (which Myntos used to do) and
displaying its own members beside one company's figures was indistinguishable
from one company's data appearing under another's name. Access is per company;
the account is the container, and it is not shown to anybody.

What is left is therefore small and mostly for the machinery: the id that
``POST /companies`` needs in order to know where new books belong, and the
permission that decides whether the caller may add them.
"""

from fastapi import APIRouter, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from myntos.api.deps import CurrentMembership, CurrentSession, CurrentUser, DbSession
from myntos.api.v1.account_profile import lock_live_user_and_session
from myntos.domain.identity import service
from myntos.domain.identity.access import Permission, permissions_for, require_permission
from myntos.domain.identity.errors import NotAMemberError
from myntos.domain.identity.models import Organization, OrganizationMembership, User, UserSession
from myntos.domain.identity.service.common import _is_control_or_line_break, is_valid_pg_int32

router = APIRouter(prefix="/organizations", tags=["organizations"])


def _validate_organization_name_input(value: str) -> str:
    if any(_is_control_or_line_break(ch) for ch in value):
        raise ValueError("navnet kan ikke inneholde linjeskift eller kontrolltegn")
    cleaned = " ".join(value.split())
    if not cleaned:
        raise ValueError("navnet må fylles ut")
    return cleaned


class OrganizationResponse(BaseModel):
    id: int
    name: str
    slug: str
    # See MembershipResponse in myntos.api.v1.auth: same flag, same purpose.
    name_is_placeholder: bool
    role: str
    permissions: list[str]


class CreateOrganizationRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=255)

    @field_validator("name", mode="before")
    @classmethod
    def _reject_control_chars(cls, value: object) -> object:
        if isinstance(value, str):
            return _validate_organization_name_input(value)
        return value


class UpdateOrganizationRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=255)

    @field_validator("name", mode="before")
    @classmethod
    def _reject_control_chars(cls, value: object) -> object:
        if isinstance(value, str):
            return _validate_organization_name_input(value)
        return value


def _organization_response(membership: OrganizationMembership) -> OrganizationResponse:
    organization = membership.organization
    return OrganizationResponse(
        id=organization.id,
        name=organization.name,
        slug=organization.slug,
        name_is_placeholder=organization.name_is_placeholder,
        role=membership.role.value,
        permissions=sorted(permission.value for permission in permissions_for(membership.role)),
    )


@router.get("")
async def list_organizations(user: CurrentUser, db: DbSession) -> list[OrganizationResponse]:
    """Every organization (account container) the signed-in caller belongs to.

    Returns each organization's id, internal name, and the caller's role and
    account-level permissions (such as ``organization:manage`` for adding new
    companies). Browser sessions only; closed to API keys (403 ``not_for_agent_keys``).
    """
    memberships = await service.list_memberships(db, user.id)
    return [_organization_response(membership) for membership in memberships]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_organization(
    payload: CreateOrganizationRequest,
    user: CurrentUser,
    session: CurrentSession,
    db: DbSession,
) -> OrganizationResponse:
    """Create another organization, with the caller as its owner.

    A regnskapsfører who takes on a client with separate access needs makes a
    second organization; anyone else never touches this.
    """
    locked_user, _ = await lock_live_user_and_session(db, user_id=user.id, session_id=session.id)
    organization = await service.create_organization(db, name=payload.name, owner=locked_user)
    membership = await service.get_membership(
        db, organization_id=organization.id, user_id=locked_user.id
    )
    response = _organization_response(membership)
    await db.commit()
    return response


@router.get("/{organization_id}")
async def get_organization(membership: CurrentMembership) -> OrganizationResponse:
    """One account the caller belongs to («organisasjon»): its name, and the caller's role on it.

    The account is what a person signs up for. It owns the companies set up
    under it and nothing anybody looks at: who may open a set of books, and
    what the caller may do in them, belong to the company
    (``GET /api/v1/companies``). This answers what the machinery needs: the
    id ``POST /api/v1/companies`` takes as ``organization_id``, and whether
    the caller's role on the account lets them add a company to it
    (``organization:manage`` in ``permissions``).

    ``name`` is here for support and for scripts, and no page shows it.
    Signup invents one («Kari Nordmann (privat)», with ``name_is_placeholder``
    true) until somebody picks another. Never show it beside a company: an
    account named after one of its companies, printed next to another
    company's figures, reads as one company's data under another's name,
    which is the one thing Myntos must never look like
    (docs/company-isolation.md).

    Every role on the account may read it. 404 ``not_a_member`` for an
    account the caller is not on, the same answer whether or not it exists.
    No key may read it (403 ``not_for_agent_keys``): a key works in one
    company and never sees the account above it (docs/agents-and-api.md
    rule 3).
    """
    require_permission(membership.role, Permission.ORGANIZATION_READ)
    return _organization_response(membership)


async def lock_organization_for_manager(
    db: DbSession,
    *,
    organization_id: int,
    user_id: int,
    session_id: int,
) -> tuple[User, UserSession, Organization, OrganizationMembership]:
    """Lock ``User -> Organization`` and verify active ``organization:manage`` membership.

    Matches the canonical ``User -> Organization -> Company`` lock order used
    by ``erasure.py`` so concurrently revoked sessions, deactivated accounts,
    deleted organizations, or demoted organization members cannot rename an
    organization or create new companies under it.
    """
    locked_user, live_session = await lock_live_user_and_session(
        db, user_id=user_id, session_id=session_id
    )
    if not is_valid_pg_int32(organization_id):
        raise NotAMemberError(f"no membership in organization {organization_id}")
    locked_org = await db.scalar(
        select(Organization)
        .where(Organization.id == organization_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_org is None:
        raise NotAMemberError(f"no membership in organization {organization_id}")
    fresh_membership = await db.scalar(
        select(OrganizationMembership)
        .where(
            OrganizationMembership.organization_id == locked_org.id,
            OrganizationMembership.user_id == locked_user.id,
        )
        .options(selectinload(OrganizationMembership.organization))
        .execution_options(populate_existing=True)
    )
    if fresh_membership is None:
        raise NotAMemberError(f"no membership in organization {locked_org.id}")
    require_permission(fresh_membership.role, Permission.ORGANIZATION_MANAGE)
    return locked_user, live_session, locked_org, fresh_membership


@router.patch("/{organization_id}")
async def update_organization(
    payload: UpdateOrganizationRequest,
    membership: CurrentMembership,
    session: CurrentSession,
    db: DbSession,
) -> OrganizationResponse:
    """Rename the account. ``name`` is 1 to 255 characters.

    The name is for the people on the account and for support; no page shows
    it (``GET /api/v1/organizations/{organization_id}`` says why). Never copy
    one of its companies' names onto it, for the reason given there.
    ``name_is_placeholder`` turns false. The ``slug`` stays as it was: it may
    already be in links, and a rename is not reason enough to break them.

    Owners and administrators of the account (``organization:manage``); 403
    ``permission_denied`` otherwise. 404 ``not_a_member`` for an account the
    caller is not on. No key may call it (403 ``not_for_agent_keys``): a key
    never reaches above its one company.
    """
    require_permission(membership.role, Permission.ORGANIZATION_MANAGE)
    _, _, locked_org, fresh_membership = await lock_organization_for_manager(
        db,
        organization_id=membership.organization_id,
        user_id=membership.user_id,
        session_id=session.id,
    )
    service.rename_organization(locked_org, payload.name)
    response = _organization_response(fresh_membership)
    await db.commit()
    return response

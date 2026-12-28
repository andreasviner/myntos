"""Enhetsregisteret snapshot and live refresh routes for ``/api/v1/companies``."""

from __future__ import annotations

import contextlib
from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel, ValidationError

from myntos.api.deps import CurrentCompany, DbSession, can_see_psd2, key_write
from myntos.api.v1.companies_schemas import CompanyResponse
from myntos.api.v1.enhetsregisteret import RegisteredUnitResponse, RoleResponse
from myntos.core.clock import as_utc
from myntos.domain.identity import register_match
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.identity.models import CompanyMembership
from myntos.domain.identity.register_match import RegisterAccess
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.integrations import brreg
from myntos.integrations.brreg import BrregError

router = APIRouter(tags=["companies"])


class RoleAccessResponse(RoleResponse):
    """A registered role, plus whether that person can open these books.

    The board list and the member list are two answers to almost the same
    question, and until this field existed nothing said whether they agreed. A
    daglig leder nobody ever invited looked exactly like one who logs in daily.

    Deliberately a subclass rather than three more fields on
    :class:`~myntos.api.v1.enhetsregisteret.RoleResponse`, for a reason that
    would otherwise bite silently: the stored register snapshot is a dump of
    ``RoleResponse``, so anything added there would be *written into the
    snapshot* and served back weeks later as though the register had said it.
    Access is resolved fresh on every read, from the membership table, which is
    the only way it can be right.

    ``access`` is never a permission and never enforces anything. See
    :mod:`myntos.domain.identity.register_match` for what a name match is
    actually worth.
    """

    access: RegisterAccess = RegisterAccess.NONE
    access_role: str | None = None
    access_name: str | None = None
    access_email: str | None = None


class RegisterResponse(BaseModel):
    """What Enhetsregisteret says about a company, and when it said it.

    Served by two endpoints with the same shape on purpose. ``GET .../register``
    hands back what is stored, without leaving the building; ``POST .../hent``
    asks Brønnøysund and hands back the answer it stored. The page that renders
    one renders the other, and does not need to know which it got.
    """

    unit: RegisteredUnitResponse
    roles: list[RoleAccessResponse]
    fetched_at: datetime


class RefreshResponse(RegisterResponse):
    """A register answer that was just fetched, and what it moved on the way in."""

    company: CompanyResponse
    changed: list[str]


async def _with_access(
    db: DbSession,
    *,
    company_id: int,
    roles: Sequence[RoleResponse],
    may_manage_members: bool,
) -> list[RoleAccessResponse]:
    """Say, for each registered role holder, whether they can see these books."""
    if not roles:
        return []
    members = [
        register_match.MemberName(
            user_id=member.user_id,
            role=member.role,
            account_name=member.user.full_name,
            verified_name=(
                member.user.government_identity.full_name
                if member.user.government_identity is not None
                else None
            ),
        )
        for member in await identity_service.list_company_members(db, company_id)
    ]
    invitations = [
        register_match.InvitedName(
            invitation_id=invitation.id,
            role=invitation.role,
            email=invitation.email,
            full_name=invitation.full_name,
        )
        for invitation in await identity_service.list_invitations(db, company_id)
    ]
    decorated: list[RoleAccessResponse] = []
    for role in roles:
        found = register_match.match_person(
            role.name, orgnr=role.orgnr, members=members, invitations=invitations
        )
        decorated.append(
            RoleAccessResponse(
                **role.model_dump(),
                access=found.access,
                access_role=None if found.role is None else found.role.value,
                access_name=found.matched_name,
                access_email=found.email if may_manage_members else None,
            )
        )
    return decorated


def _role_response(role: brreg.Role) -> RoleResponse:
    return RoleResponse(
        group=role.group,
        group_description=role.group_description,
        code=role.code,
        description=role.description,
        name=role.name,
        orgnr=role.orgnr,
        elected_by=role.elected_by,
    )


async def _refresh(
    db: DbSession,
    company: Company,
    membership: CompanyMembership,
    *,
    include_psd2: bool = True,
) -> RefreshResponse:
    """Read the register and copy what it says onto ``company``."""
    from myntos.api.v1.companies import _company_response_with_counts

    require_non_test_company(company, feature="Oppslag mot Enhetsregisteret")
    orgnr = require_company_orgnr(company, feature="Oppslag mot Enhetsregisteret")
    unit = await brreg.lookup_unit(orgnr)
    changed = await ledger_service.refresh_company_from_register(db, company=company, unit=unit)
    roles: list[brreg.Role] | None = None
    with contextlib.suppress(BrregError):
        roles = await brreg.fetch_roles(orgnr, parent_orgnr=unit.parent_orgnr)

    unit_response = RegisteredUnitResponse(**asdict(unit))
    role_responses = None if roles is None else [_role_response(role) for role in roles]
    snapshot = await ledger_service.store_register_snapshot(
        db,
        company=company,
        unit=unit_response.model_dump(mode="json"),
        roles=(
            None
            if role_responses is None
            else [item.model_dump(mode="json") for item in role_responses]
        ),
    )
    return RefreshResponse(
        company=await _company_response_with_counts(
            db, company, membership, include_psd2=include_psd2
        ),
        changed=changed,
        unit=unit_response,
        roles=await _with_access(
            db,
            company_id=company.id,
            roles=[RoleResponse(**item) for item in snapshot.roles],
            may_manage_members=True,
        ),
        fetched_at=as_utc(snapshot.fetched_at),
    )


@router.get("/companies/{company_id}/register")
async def read_register(context: CurrentCompany, db: DbSession) -> RegisterResponse | None:
    """What the register last said about this company, without asking it again.

    ``null`` when nothing has been stored yet, or when everything stored was
    fetched under an orgnr this company no longer has.

    This is what a page load should use. Asking Brønnøysund on every visit
    spends a round trip on an answer that changes a few times a year, and makes
    the page depend on a service that has nothing to do with whether the books
    work. ``POST .../hent`` stays the way to ask for a fresh one.

    Readable by anyone with ``ledger:read``, unlike the refresh: this is a lookup
    of what is already stored, and it writes nothing. Zero-books roles
    (``ansatt``) are refused with 403 because this endpoint maps registered
    board members onto company access.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    if context.company.is_test:
        return None
    snapshot = await ledger_service.get_register_snapshot(db, company=context.company)
    if snapshot is None:
        return None
    try:
        unit = RegisteredUnitResponse(**snapshot.unit)
        stored = [RoleResponse(**role) for role in snapshot.roles]
    except ValidationError:
        return None
    return RegisterResponse(
        unit=unit,
        roles=await _with_access(
            db,
            company_id=context.company.id,
            roles=stored,
            may_manage_members=has_permission(context.membership.role, Permission.MEMBER_MANAGE),
        ),
        fetched_at=as_utc(snapshot.fetched_at),
    )


@router.post(
    "/companies/{company_id}/hent",
    openapi_extra=key_write("hente selskapets opplysninger fra Enhetsregisteret på nytt"),
)
async def refresh_company(
    request: Request, context: CurrentCompany, db: DbSession
) -> RefreshResponse:
    """Re-read everything Enhetsregisteret says about this company.

    The register is the authority for the address, the organisasjonsform, the
    næringskode, the contact details and (the two that decide what an invoice
    may claim) the VAT and Foretaksregisteret markings. Businesses move, cross
    the VAT threshold and change their næring, and none of those events tells
    Myntos anything. This is how the copy catches up.

    ``ORGANIZATION_MANAGE`` because it can change what every future
    salgsdokument claims about the seller, which is the same reason editing
    those fields by hand needs it.

    The name is deliberately not touched (see
    :func:`myntos.domain.ledger.service.refresh_company_from_register`).

    With a key, ``roles`` comes back empty. Signed in, each board member
    carries whether they have access to these books, and who has access is
    never a key's to read (docs/agents-and-api.md rule 5, the reason
    ``GET …/register`` is closed to keys). The board itself is public: read it
    from ``GET /api/v1/enhetsregisteret/{orgnr}/roller``.
    Refuses 409 ``test_company_forbidden`` on test companies.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    require_non_test_company(context.company, feature="Oppslag mot Enhetsregisteret")
    require_company_orgnr(context.company, feature="Oppslag mot Enhetsregisteret")
    refreshed = await _refresh(
        db,
        context.company,
        context.membership,
        include_psd2=can_see_psd2(request, context),
    )
    if context.agent_key is not None:
        refreshed.roles = []
    return refreshed

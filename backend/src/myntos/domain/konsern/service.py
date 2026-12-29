"""Business logic for group consolidation (konsern), Mellombalanse, RF-1321 & advanced tax.

Security boundary:
- Every group, member, elimination, and schedule belongs to ``company.id`` and
  is queried strictly with ``company_id == company.id`` (404 across tenants).
- Before adding a member company or reading ANY consolidated figures across
  member companies, the service verifies that the calling user holds an active
  :class:`~myntos.domain.identity.models.CompanyMembership` carrying
  :attr:`~myntos.domain.identity.access.Permission.LEDGER_READ` on EVERY
  ``member_company_id`` in the group, and refuses cross-company reads when
  called with a single-company agent key.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.auth import agent_keys
from myntos.auth.company_2fa import non_2fa_compliant_company_ids
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.identity.models import AgentKey, CompanyMembership, User, UserSession
from myntos.domain.konsern.avanser_skatt import (
    ZERO,
    _q2,
)
from myntos.domain.konsern.consolidation import (
    HUNDRED as HUNDRED,
)
from myntos.domain.konsern.consolidation import (
    ConsolidatedLine as ConsolidatedLine,
)
from myntos.domain.konsern.consolidation import (
    ConsolidatedMemberSummary as ConsolidatedMemberSummary,
)
from myntos.domain.konsern.consolidation import (
    ConsolidatedReport as ConsolidatedReport,
)
from myntos.domain.konsern.consolidation import (
    _infer_account_type as _infer_account_type,
)
from myntos.domain.konsern.consolidation import (
    build_consolidated_report,
)
from myntos.domain.konsern.errors import (
    DuplicateKonsernMemberError,
    InvalidKonsernDataError,
    KonsernEliminationNotFoundError,
    KonsernGroupNotFoundError,
    KonsernMemberNotFoundError,
    UnauthorizedGroupMemberError,
)
from myntos.domain.konsern.models import (
    VALID_MEMBER_ROLES,
    CompanyGroup,
    CompanyGroupMember,
    GroupMemberRole,
    IntercompanyElimination,
)
from myntos.domain.konsern.reports import (
    MellombalanseReport,
    Rf1321Report,
    build_rf1321_xml,
    compute_mellombalanse,
    compute_rf1321,
    get_schedule,
    upsert_schedule,
)
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.test_company import require_non_test_company

MAX_ELIMINATION_AMOUNT = Decimal("999999999999.99")
_MAX_PG_INT32 = 2_147_483_647


def _require_no_nul(*values: str | None) -> None:
    for val in values:
        if val is not None and "\x00" in val:
            raise InvalidKonsernDataError("feltet inneholder ugyldige tegn")


# --- Data transfer structures -----------------------------------------------------------


@dataclass(frozen=True)
class GroupMemberView:
    id: int
    group_id: int
    member_company_id: int
    member_company_name: str
    member_orgnr: str | None
    ownership_percent: Decimal
    role: str


@dataclass(frozen=True)
class GroupView:
    id: int
    company_id: int
    name: str
    description: str | None
    created_at: datetime
    members: tuple[GroupMemberView, ...]


# --- Helpers ----------------------------------------------------------------------------


async def _load_group(
    db: AsyncSession, *, company: Company, group_id: int, for_update: bool = False
) -> CompanyGroup:
    if group_id < 1 or group_id > _MAX_PG_INT32:
        raise KonsernGroupNotFoundError("finner ikke konsernet")
    stmt = (
        select(CompanyGroup)
        .options(selectinload(CompanyGroup.members), selectinload(CompanyGroup.eliminations))
        .where(CompanyGroup.id == group_id, CompanyGroup.company_id == company.id)
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    group = await db.scalar(stmt)
    if group is None:
        raise KonsernGroupNotFoundError("finner ikke konsernet")
    return group


async def _verify_member_access(
    db: AsyncSession,
    *,
    parent_company: Company,
    user_id: int,
    member_company_ids: Sequence[int],
    agent_key: AgentKey | None,
    not_found_on_missing: bool = False,
    session: UserSession | None = None,
) -> dict[int, Company]:
    """Verify caller holds ``CompanyMembership`` with ``ledger:read`` on EVERY company."""
    unique_ids = sorted(set(member_company_ids))
    if not unique_ids:
        return {}
    if any(cid < 1 or cid > _MAX_PG_INT32 for cid in unique_ids):
        if not_found_on_missing:
            raise CompanyNotFoundError("finner ikke selskapet eller du mangler tilgang")
        raise UnauthorizedGroupMemberError(
            "Du mangler lesetilgang (ledger:read) til ett eller flere selskaper i konsernet."
        )

    if agent_key is not None:
        for cid in unique_ids:
            if cid != parent_company.id:
                raise UnauthorizedGroupMemberError(
                    "En selskapsbundet API-nøkkel kan ikke lese regnskapstall på tvers av "
                    "selskaper i konsernet. Logg inn i Myntos for å kjøre konsernkonsolidering."
                )

    rows = (
        await db.execute(
            select(Company, CompanyMembership)
            .join(CompanyMembership, CompanyMembership.company_id == Company.id)
            .where(
                Company.id.in_(unique_ids),
                Company.closed_at.is_(None),
                CompanyMembership.user_id == user_id,
            )
        )
    ).all()

    allowed: dict[int, Company] = {}
    for comp, membership in rows:
        if has_permission(membership.role, Permission.LEDGER_READ):
            allowed[comp.id] = comp

    missing = [cid for cid in unique_ids if cid not in allowed]
    if missing:
        if not_found_on_missing:
            raise CompanyNotFoundError("finner ikke selskapet eller du mangler tilgang")
        raise UnauthorizedGroupMemberError(
            "Du mangler lesetilgang (ledger:read) til ett eller flere selskaper i konsernet."
        )

    # Enforce per-company mandatory 2FA policy on every subsidiary in the group
    # so a non-2FA user cannot read a 2FA-protected subsidiary via a non-2FA parent.
    from myntos.auth import passkeys as passkey_auth

    user = await db.get(User, user_id)
    if user is None or not user.is_active or user.deleted_at is not None:
        if not_found_on_missing:
            raise CompanyNotFoundError("finner ikke selskapet eller du mangler tilgang")
        raise UnauthorizedGroupMemberError(
            "Du mangler lesetilgang (ledger:read) til ett eller flere selskaper i konsernet."
        )
    for comp in allowed.values():
        await passkey_auth.assert_company_2fa_satisfied(db, comp, user, session=session)
    return allowed


async def _ensure_no_ownership_cycle(
    db: AsyncSession,
    *,
    user_id: int,
    group: CompanyGroup,
    member_company_id: int,
    role: str,
) -> None:
    """Reject circular parent/subsidiary ownership loops across the user's open groups.

    Strictly restricted to groups owned by open companies where ``user_id``
    holds ``CompanyMembership`` with ``ledger:read`` so cycle detection never
    probes or reveals unowned corporate groups.
    """
    if role == GroupMemberRole.DATTER.value:
        parents = {
            m.member_company_id for m in group.members if m.role == GroupMemberRole.MOR.value
        }
        parents.add(group.company_id)
        proposed_edges = [(parent_id, member_company_id) for parent_id in parents]
    else:
        children = {
            m.member_company_id for m in group.members if m.role == GroupMemberRole.DATTER.value
        }
        proposed_edges = [(member_company_id, child_id) for child_id in children]

    for parent_id, child_id in proposed_edges:
        if parent_id == child_id:
            raise InvalidKonsernDataError(
                "Kan ikke legge til selskapet fordi det skaper en sirkulær eierstruktur "
                "(mor/datter-løkke) i konsernet"
            )
    if not proposed_edges:
        return

    owner_rows = (
        await db.execute(
            select(Company.id, CompanyMembership.role)
            .join(CompanyMembership, CompanyMembership.company_id == Company.id)
            .where(
                Company.closed_at.is_(None),
                CompanyMembership.user_id == user_id,
            )
        )
    ).all()
    authorized_owner_ids = {
        int(cid) for cid, m_role in owner_rows if has_permission(m_role, Permission.LEDGER_READ)
    }
    if not authorized_owner_ids:
        return

    existing_groups = list(
        await db.scalars(
            select(CompanyGroup)
            .options(selectinload(CompanyGroup.members))
            .where(CompanyGroup.company_id.in_(authorized_owner_ids))
        )
    )
    adjacency: dict[int, set[int]] = defaultdict(set)
    for grp in existing_groups:
        grp_parents = {
            m.member_company_id for m in grp.members if m.role == GroupMemberRole.MOR.value
        }
        grp_parents.add(grp.company_id)
        grp_children = {
            m.member_company_id for m in grp.members if m.role == GroupMemberRole.DATTER.value
        }
        for p_id in grp_parents:
            for c_id in grp_children:
                if p_id != c_id:
                    adjacency[p_id].add(c_id)

    for parent_id, child_id in proposed_edges:
        # Check if ``parent_id`` is already reachable from ``child_id`` in the
        # directed parent -> subsidiary graph.
        visited: set[int] = {child_id}
        queue: deque[int] = deque([child_id])
        while queue:
            current = queue.popleft()
            if current == parent_id:
                raise InvalidKonsernDataError(
                    "Kan ikke legge til selskapet fordi det skaper en sirkulær eierstruktur "
                    "(mor/datter-løkke) i konsernet"
                )
            for nxt in adjacency.get(current, ()):
                if nxt not in visited:
                    visited.add(nxt)
                    queue.append(nxt)


# --- Group & Member CRUD ----------------------------------------------------------------


async def list_groups(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    pinned_company_id: int | None = None,
    session: UserSession | None = None,
) -> list[GroupView]:
    groups = list(
        await db.scalars(
            select(CompanyGroup)
            .options(selectinload(CompanyGroup.members))
            .where(CompanyGroup.company_id == company.id)
            .order_by(CompanyGroup.id)
        )
    )
    member_ids = {m.member_company_id for g in groups for m in g.members}
    if pinned_company_id is not None:
        # Rule 9: a single-company agent key must never learn names/orgnrs of
        # sibling companies its person keeps in the same corporate group.
        member_ids = {cid for cid in member_ids if cid == pinned_company_id}
    # Only expose names/orgnrs of open member companies the caller actually has
    # ledger:read on AND satisfies mandatory company 2FA for (SEC-02).
    names_by_id: dict[int, tuple[str, str | None]] = {}
    if member_ids:
        rows = (
            await db.execute(
                select(Company, CompanyMembership)
                .join(CompanyMembership, CompanyMembership.company_id == Company.id)
                .where(
                    Company.id.in_(member_ids),
                    Company.closed_at.is_(None),
                    CompanyMembership.user_id == user_id,
                )
            )
        ).all()
        readable_pairs = [
            (comp, membership)
            for comp, membership in rows
            if has_permission(membership.role, Permission.LEDGER_READ)
        ]
        if readable_pairs:
            user = await db.get(User, user_id)
            locked_ids = (
                {comp.id for comp, _ in readable_pairs}
                if user is None or not user.is_active or user.deleted_at is not None
                else await non_2fa_compliant_company_ids(db, readable_pairs, user, session=session)
            )
            for comp, _ in readable_pairs:
                if comp.id not in locked_ids:
                    names_by_id[comp.id] = (
                        str(comp.name),
                        str(comp.orgnr) if comp.orgnr is not None else None,
                    )

    views: list[GroupView] = []
    for g in groups:
        mviews = tuple(
            GroupMemberView(
                id=m.id,
                group_id=g.id,
                member_company_id=m.member_company_id,
                member_company_name=names_by_id.get(
                    m.member_company_id, ("Uautorisert selskap", None)
                )[0],
                member_orgnr=names_by_id.get(m.member_company_id, ("", None))[1],
                ownership_percent=m.ownership_percent,
                role=m.role,
            )
            for m in g.members
            if pinned_company_id is None or m.member_company_id == pinned_company_id
        )
        views.append(
            GroupView(
                id=g.id,
                company_id=g.company_id,
                name=g.name,
                description=g.description,
                created_at=g.created_at,
                members=mviews,
            )
        )
    return views


async def create_group(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    name: str,
    description: str | None = None,
) -> GroupView:
    _require_no_nul(name, description)
    cleaned = name.strip()
    if not cleaned:
        raise InvalidKonsernDataError("Konsernnavn må fylles ut")
    group = CompanyGroup(
        company_id=company.id,
        name=cleaned,
        description=description.strip() if description and description.strip() else None,
        created_by_user_id=user_id,
    )
    db.add(group)
    await db.flush()

    # Automatically include the owning company as parent ('mor') at 100 %.
    parent_member = CompanyGroupMember(
        company_id=company.id,
        group_id=group.id,
        member_company_id=company.id,
        ownership_percent=HUNDRED,
        role=GroupMemberRole.MOR.value,
    )
    db.add(parent_member)
    await db.flush()

    return GroupView(
        id=group.id,
        company_id=group.company_id,
        name=group.name,
        description=group.description,
        created_at=group.created_at,
        members=(
            GroupMemberView(
                id=parent_member.id,
                group_id=group.id,
                member_company_id=company.id,
                member_company_name=company.name,
                member_orgnr=company.orgnr,
                ownership_percent=parent_member.ownership_percent,
                role=parent_member.role,
            ),
        ),
    )


async def delete_group(db: AsyncSession, *, company: Company, group_id: int) -> None:
    group = await _load_group(db, company=company, group_id=group_id, for_update=True)
    await db.delete(group)
    await db.flush()


async def add_group_member(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    agent_key: AgentKey | None,
    group_id: int,
    member_company_id: int,
    ownership_percent: Decimal = HUNDRED,
    role: str = GroupMemberRole.DATTER.value,
    session: UserSession | None = None,
) -> GroupMemberView:
    cleaned_role = role.strip().lower()
    if cleaned_role not in VALID_MEMBER_ROLES:
        raise InvalidKonsernDataError("Rolle i konsernet må være 'mor' eller 'datter'")
    if (
        not ownership_percent.is_finite()
        or ownership_percent <= ZERO
        or ownership_percent > HUNDRED
    ):
        raise InvalidKonsernDataError("Eierandel må være mellom 0,01 % og 100,00 %")
    pct = _q2(ownership_percent)
    if pct <= ZERO or pct > HUNDRED:
        raise InvalidKonsernDataError("Eierandel må være mellom 0,01 % og 100,00 %")
    if cleaned_role == GroupMemberRole.MOR.value and pct != HUNDRED:
        raise InvalidKonsernDataError("Eierandel for morselskap må være 100,00 %")

    allowed = await _verify_member_access(
        db,
        parent_company=company,
        user_id=user_id,
        member_company_ids=[member_company_id],
        agent_key=agent_key,
        not_found_on_missing=True,
        session=session,
    )
    target = allowed[member_company_id]
    if bool(getattr(company, "is_test", False)) != bool(getattr(target, "is_test", False)):
        require_non_test_company(
            target if getattr(target, "is_test", False) else company,
            feature="Blanding av testforetak og ekte selskap i konsern",
        )

    # Lock both verified companies in ascending id order before locking the group
    # so concurrent mutual A->B / B->A member additions serialize without deadlock,
    # then re-verify open status, live memberships, and fresh 2FA under lock.
    lock_company_ids = sorted({company.id, target.id})
    locked_companies = {
        c.id: c
        for c in (
            await db.scalars(
                select(Company)
                .where(Company.id.in_(lock_company_ids), Company.closed_at.is_(None))
                .order_by(Company.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).all()
    }
    if company.id not in locked_companies or target.id not in locked_companies:
        raise CompanyNotFoundError("finner ikke selskapet eller du mangler tilgang")
    live_user = await db.scalar(
        select(User)
        .where(User.id == user_id, User.is_active.is_(True), User.deleted_at.is_(None))
        .execution_options(populate_existing=True)
    )
    if live_user is None:
        raise CompanyNotFoundError("finner ikke selskapet eller du mangler tilgang")
    locked_memberships = {
        m.company_id: m
        for m in (
            await db.scalars(
                select(CompanyMembership)
                .where(
                    CompanyMembership.company_id.in_(lock_company_ids),
                    CompanyMembership.user_id == live_user.id,
                )
                .execution_options(populate_existing=True)
            )
        ).all()
    }
    parent_m = locked_memberships.get(company.id)
    target_m = locked_memberships.get(target.id)
    if (
        parent_m is None
        or target_m is None
        or not has_permission(target_m.role, Permission.LEDGER_READ)
    ):
        raise CompanyNotFoundError("finner ikke selskapet eller du mangler tilgang")
    require_permission(parent_m.role, Permission.LEDGER_WRITE)
    for cid in lock_company_ids:
        await agent_keys.assert_fresh_company_2fa(
            db, company=locked_companies[cid], user=live_user, session=session
        )
    target = locked_companies[target.id]
    group = await _load_group(db, company=company, group_id=group_id, for_update=True)

    if any(m.member_company_id == target.id for m in group.members):
        raise DuplicateKonsernMemberError("Selskapet er allerede lagt til i konsernet")
    if cleaned_role == GroupMemberRole.MOR.value and any(
        m.role == GroupMemberRole.MOR.value for m in group.members
    ):
        raise InvalidKonsernDataError("Konsernet har allerede et morselskap")
    if cleaned_role == GroupMemberRole.DATTER.value and target.id == company.id:
        raise InvalidKonsernDataError(
            "Morselskapet kan ikke legges til som datterselskap i eget konsern"
        )

    await _ensure_no_ownership_cycle(
        db,
        user_id=user_id,
        group=group,
        member_company_id=target.id,
        role=cleaned_role,
    )

    member = CompanyGroupMember(
        company_id=company.id,
        group_id=group.id,
        member_company_id=target.id,
        ownership_percent=pct,
        role=cleaned_role,
    )
    db.add(member)
    try:
        await db.flush()
    except IntegrityError as exc:
        raise DuplicateKonsernMemberError("Selskapet er allerede lagt til i konsernet") from exc

    return GroupMemberView(
        id=member.id,
        group_id=group.id,
        member_company_id=target.id,
        member_company_name=target.name,
        member_orgnr=target.orgnr,
        ownership_percent=member.ownership_percent,
        role=member.role,
    )


async def remove_group_member(
    db: AsyncSession, *, company: Company, group_id: int, member_id: int
) -> None:
    if member_id < 1 or member_id > _MAX_PG_INT32:
        raise KonsernMemberNotFoundError("finner ikke konsernselskapet")
    await _load_group(db, company=company, group_id=group_id, for_update=True)
    member = await db.scalar(
        select(CompanyGroupMember)
        .where(
            CompanyGroupMember.id == member_id,
            CompanyGroupMember.group_id == group_id,
            CompanyGroupMember.company_id == company.id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if member is None:
        raise KonsernMemberNotFoundError("finner ikke konsernselskapet")
    await db.delete(member)
    await db.flush()


# --- Intercompany Eliminations ----------------------------------------------------------


async def list_eliminations(
    db: AsyncSession,
    *,
    company: Company,
    group_id: int,
    financial_year: int | None = None,
) -> list[IntercompanyElimination]:
    await _load_group(db, company=company, group_id=group_id)
    query = select(IntercompanyElimination).where(
        IntercompanyElimination.company_id == company.id,
        IntercompanyElimination.group_id == group_id,
    )
    if financial_year is not None:
        query = query.where(IntercompanyElimination.financial_year == financial_year)
    query = query.order_by(
        IntercompanyElimination.financial_year.desc(), IntercompanyElimination.id
    )
    return list(await db.scalars(query))


async def create_elimination(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    group_id: int,
    financial_year: int,
    account_number: str,
    description: str,
    debit: Decimal = ZERO,
    credit: Decimal = ZERO,
) -> IntercompanyElimination:
    await _load_group(db, company=company, group_id=group_id, for_update=True)
    if not 2000 <= financial_year <= 2100:
        raise InvalidKonsernDataError("Regnskapsår må være mellom 2000 og 2100")
    _require_no_nul(account_number, description)
    acc = account_number.strip()
    desc = description.strip()
    if not acc or len(acc) > 32:
        raise InvalidKonsernDataError("Kontonummer må oppgis (maks 32 tegn)")
    if not desc:
        raise InvalidKonsernDataError("Beskrivelse av elimineringen må fylles ut")
    if (
        not debit.is_finite()
        or not credit.is_finite()
        or debit > MAX_ELIMINATION_AMOUNT
        or credit > MAX_ELIMINATION_AMOUNT
    ):
        raise InvalidKonsernDataError(
            "Debet og kredit må være endelige beløp innenfor tillatt område"
        )
    d = _q2(debit)
    c = _q2(credit)
    if d < ZERO or c < ZERO:
        raise InvalidKonsernDataError("Debet og kredit kan ikke være negative")
    if d == ZERO and c == ZERO:
        raise InvalidKonsernDataError("Enten debet eller kredit må være større enn null")
    if d > ZERO and c > ZERO:
        raise InvalidKonsernDataError("Før enten debet eller kredit på hver elimineringslinje")

    row = IntercompanyElimination(
        company_id=company.id,
        group_id=group_id,
        financial_year=financial_year,
        account_number=acc,
        description=desc,
        debit=d,
        credit=c,
        created_by_user_id=user_id,
    )
    db.add(row)
    await db.flush()
    return row


async def delete_elimination(
    db: AsyncSession, *, company: Company, group_id: int, elimination_id: int
) -> None:
    if elimination_id < 1 or elimination_id > _MAX_PG_INT32:
        raise KonsernEliminationNotFoundError("finner ikke elimineringslinjen")
    await _load_group(db, company=company, group_id=group_id, for_update=True)
    row = await db.scalar(
        select(IntercompanyElimination)
        .where(
            IntercompanyElimination.id == elimination_id,
            IntercompanyElimination.group_id == group_id,
            IntercompanyElimination.company_id == company.id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise KonsernEliminationNotFoundError("finner ikke elimineringslinjen")
    await db.delete(row)
    await db.flush()


# --- Group Consolidation Engine ---------------------------------------------------------


async def consolidate_group(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    agent_key: AgentKey | None,
    group_id: int,
    financial_year: int,
    session: UserSession | None = None,
) -> ConsolidatedReport:
    """Compute consolidated Resultatregnskap & Balanse across authorized member companies."""
    if not 2000 <= financial_year <= 2100:
        raise InvalidKonsernDataError("Regnskapsår må være mellom 2000 og 2100")
    group = await _load_group(db, company=company, group_id=group_id)
    if not group.members:
        raise InvalidKonsernDataError("Konsernet har ingen registrerte selskaper")

    # CRITICAL SECURITY CHECK: verify caller has ledger:read on EVERY member BEFORE reading.
    member_companies = await _verify_member_access(
        db,
        parent_company=company,
        user_id=user_id,
        member_company_ids=[m.member_company_id for m in group.members],
        agent_key=agent_key,
        not_found_on_missing=False,
        session=session,
    )
    eliminations = await list_eliminations(
        db, company=company, group_id=group.id, financial_year=financial_year
    )
    return await build_consolidated_report(
        db,
        group=group,
        member_companies=member_companies,
        eliminations=eliminations,
        financial_year=financial_year,
    )


__all__ = [
    "ConsolidatedLine",
    "ConsolidatedMemberSummary",
    "ConsolidatedReport",
    "MellombalanseReport",
    "Rf1321Report",
    "build_rf1321_xml",
    "compute_mellombalanse",
    "compute_rf1321",
    "get_schedule",
    "upsert_schedule",
]

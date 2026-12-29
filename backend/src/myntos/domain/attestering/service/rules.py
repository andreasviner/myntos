"""Approval rule CRUD, role satisfaction checks, and deterministic rule evaluation."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.attestering.errors import (
    ApprovalForbiddenError,
    ApprovalRuleNotFoundError,
    InvalidApprovalError,
)
from myntos.domain.attestering.models import (
    AttesteringRule,
    DocumentKind,
    RequiredApproverRole,
    RuleDocumentKind,
)
from myntos.domain.attestering.service.types import (
    _MAX_PG_INT32,
    RuleCreateInput,
    RuleUpdateInput,
    RuleView,
    _check_amount_range,
    _clean_bound,
    _clean_name,
    _clean_priority,
)
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.models import CompanyMembership, OrganizationRole, User
from myntos.domain.ledger import dimensions, parties
from myntos.domain.ledger.lookups import user_names_by_id as _user_names
from myntos.domain.ledger.models import (
    Company,
    DimensionType,
    DimensionValue,
    Party,
    PartyType,
)


def _role_satisfies(role: OrganizationRole, required: RequiredApproverRole) -> bool:
    """Whether ``role`` meets or exceeds ``required`` for approving a request.

    ``viewer`` and ``revisor`` are strictly read-only and never satisfy any
    approval requirement. ``accountant`` requires ``regnskapsforer`` / ``admin`` /
    ``owner``, ``admin`` requires ``admin`` / ``owner``, and ``owner`` requires
    ``owner``.
    """
    if not has_permission(role, Permission.LEDGER_WRITE):
        return False
    if required is RequiredApproverRole.OWNER:
        return role is OrganizationRole.OWNER
    if required is RequiredApproverRole.ADMIN:
        return role in (OrganizationRole.OWNER, OrganizationRole.ADMIN)
    if required is RequiredApproverRole.ACCOUNTANT:
        return role in (
            OrganizationRole.OWNER,
            OrganizationRole.ADMIN,
            OrganizationRole.REGNSKAPSFORER,
        )
    return True


_REQUIRED_ROLE_RANK: dict[RequiredApproverRole, int] = {
    RequiredApproverRole.MEMBER: 1,
    RequiredApproverRole.ACCOUNTANT: 2,
    RequiredApproverRole.ADMIN: 3,
    RequiredApproverRole.OWNER: 4,
}


@dataclass(frozen=True)
class EffectiveRuleMatch:
    """Strictest union across all active approval rules matching one document."""

    primary_rule: AttesteringRule
    blocking_rule: AttesteringRule | None
    required_role: RequiredApproverRole
    require_two_approvers: bool
    block_payment_until_approved: bool
    matching_rules: tuple[AttesteringRule, ...]
    designated_approver_ids: tuple[int, ...] = ()


def _document_kinds_overlap(kind_a: str, kind_b: str) -> bool:
    return (
        kind_a == RuleDocumentKind.ALLE.value
        or kind_b == RuleDocumentKind.ALLE.value
        or kind_a == kind_b
    )


def _rule_strictness_key(rule: AttesteringRule) -> tuple[int, bool, bool, bool, int, int]:
    return (
        -_REQUIRED_ROLE_RANK[RequiredApproverRole(rule.required_role)],
        not rule.block_payment_until_approved,
        not rule.require_two_approvers,
        rule.approver_user_id is None,
        rule.priority,
        rule.id,
    )


def _require_manage_rules(actor_role: OrganizationRole) -> None:
    """Fail closed unless the caller holds ``organization:manage``."""
    if not has_permission(actor_role, Permission.ORGANIZATION_MANAGE):
        raise ApprovalForbiddenError("bare administrator eller eier kan endre attesteringsregler")


def _require_owner_for_owner_rule(
    actor_role: OrganizationRole,
    *roles: RequiredApproverRole | str | None,
) -> None:
    """Refuse non-owner creation, modification, or deletion of OWNER-only approval rules."""
    if actor_role is OrganizationRole.OWNER:
        return
    for candidate in roles:
        if candidate is None:
            continue
        val = candidate.value if isinstance(candidate, RequiredApproverRole) else str(candidate)
        if val == RequiredApproverRole.OWNER.value:
            raise ApprovalForbiddenError(
                "bare eier kan opprette, endre eller slette attesteringsregler som krever eier"
            )


async def _assert_not_outranking_owner_rules(
    db: AsyncSession,
    company: Company,
    *,
    actor_role: OrganizationRole,
    active: bool,
    priority: int,
    document_kind: str,
    exclude_rule_id: int | None = None,
) -> None:
    """Forbid non-owners from placing an active rule at or ahead of any active OWNER rule."""
    if actor_role is OrganizationRole.OWNER or not active:
        return
    stmt = select(AttesteringRule).where(
        AttesteringRule.company_id == company.id,
        AttesteringRule.active.is_(True),
        AttesteringRule.required_role == RequiredApproverRole.OWNER.value,
    )
    if exclude_rule_id is not None:
        stmt = stmt.where(AttesteringRule.id != exclude_rule_id)
    owner_rules = list(await db.scalars(stmt))
    for owner_rule in owner_rules:
        if _document_kinds_overlap(owner_rule.document_kind, document_kind) and (
            priority <= owner_rule.priority
        ):
            raise ApprovalForbiddenError(
                "bare eier kan sette høyere eller lik prioritet som en aktiv eier-regel"
            )


async def _active_member_roles(db: AsyncSession, company: Company) -> dict[int, OrganizationRole]:
    """Return ``{user_id: role}`` for active, non-deleted members of ``company``."""
    rows = await db.execute(
        select(CompanyMembership.user_id, CompanyMembership.role)
        .join(User, User.id == CompanyMembership.user_id)
        .where(
            CompanyMembership.company_id == company.id,
            User.is_active.is_(True),
            User.deleted_at.is_(None),
        )
    )
    return {int(uid): OrganizationRole(role) for uid, role in rows.tuples()}


async def _validate_rule_references(
    db: AsyncSession,
    company: Company,
    *,
    party_id: int | None,
    dimension_value_id: int | None,
    approver_user_id: int | None,
    required_role: RequiredApproverRole = RequiredApproverRole.ADMIN,
) -> None:
    """Verify supplier, dimension value, and designated approver belong to ``company``."""
    if party_id is not None:
        party = await parties.get_party(db, company=company, party_pk=party_id)
        if party.party_type is not PartyType.LEVERANDOR:
            raise InvalidApprovalError(
                f"«{party.name}» er registrert som kunde, ikke leverandør. Velg en leverandør"
            )
    if dimension_value_id is not None:
        await dimensions.get_value(db, company=company, value_pk=dimension_value_id)
    if approver_user_id is not None:
        if approver_user_id < 1 or approver_user_id > _MAX_PG_INT32:
            raise InvalidApprovalError("valgt godkjenner er ikke medlem av dette selskapet")
        # Resolve through CompanyMembership + active User strictly inside
        # company.id so no caller can probe external user_ids or pin a
        # deactivated/deleted user who can never sign in to approve.
        membership = await db.scalar(
            select(CompanyMembership)
            .join(User, User.id == CompanyMembership.user_id)
            .where(
                CompanyMembership.company_id == company.id,
                CompanyMembership.user_id == approver_user_id,
                User.is_active.is_(True),
                User.deleted_at.is_(None),
            )
        )
        if membership is None:
            raise InvalidApprovalError("valgt godkjenner er ikke medlem av dette selskapet")
        if not has_permission(membership.role, Permission.LEDGER_WRITE):
            raise InvalidApprovalError(
                "valgt godkjenner har bare lesetilgang (leser eller revisor) og kan ikke attestere"
            )
        if required_role is RequiredApproverRole.OWNER and not _role_satisfies(
            membership.role, required_role
        ):
            raise InvalidApprovalError("valgt godkjenner må ha rollen eier når regelen krever eier")


async def _party_names(
    db: AsyncSession, company: Company, party_ids: Sequence[int | None]
) -> dict[int, str]:
    ids = sorted({pid for pid in party_ids if pid is not None})
    if not ids:
        return {}
    rows = await db.execute(
        select(Party.id, Party.name).where(Party.company_id == company.id, Party.id.in_(ids))
    )
    return {int(row[0]): str(row[1]) for row in rows}


async def _dimension_labels(
    db: AsyncSession, company: Company, value_ids: Sequence[int | None]
) -> dict[int, str]:
    ids = sorted({vid for vid in value_ids if vid is not None})
    if not ids:
        return {}
    rows = await db.execute(
        select(DimensionValue.id, DimensionType.description, DimensionValue.description)
        .join(DimensionType, DimensionType.id == DimensionValue.dimension_type_id)
        .where(DimensionType.company_id == company.id, DimensionValue.id.in_(ids))
    )
    return {int(vid): f"{dtype}: {vdesc}" for vid, dtype, vdesc in rows.tuples()}


async def _hydrate_rules(
    db: AsyncSession, company: Company, rules: Sequence[AttesteringRule]
) -> list[RuleView]:
    if not rules:
        return []
    party_map = await _party_names(db, company, [r.party_id for r in rules])
    dim_map = await _dimension_labels(db, company, [r.dimension_value_id for r in rules])
    user_map = await _user_names(
        db,
        [uid for r in rules for uid in (r.approver_user_id, r.created_by_user_id)],
    )
    return [
        RuleView(
            id=r.id,
            company_id=r.company_id,
            name=r.name,
            priority=r.priority,
            active=r.active,
            document_kind=RuleDocumentKind(r.document_kind),
            min_amount=r.min_amount,
            max_amount=r.max_amount,
            party_id=r.party_id,
            party_name=party_map.get(r.party_id) if r.party_id is not None else None,
            dimension_value_id=r.dimension_value_id,
            dimension_label=(
                dim_map.get(r.dimension_value_id) if r.dimension_value_id is not None else None
            ),
            required_role=RequiredApproverRole(r.required_role),
            approver_user_id=r.approver_user_id,
            approver_name=(
                user_map.get(r.approver_user_id) if r.approver_user_id is not None else None
            ),
            require_two_approvers=r.require_two_approvers,
            block_payment_until_approved=r.block_payment_until_approved,
            created_by_user_id=r.created_by_user_id,
            created_by_name=(
                user_map.get(r.created_by_user_id) if r.created_by_user_id is not None else None
            ),
            created_at=r.created_at,
        )
        for r in rules
    ]


async def get_rule_row(
    db: AsyncSession,
    *,
    company: Company,
    rule_id: int,
    for_update: bool = False,
) -> AttesteringRule:
    """Load one approval rule scoped strictly to ``company.id`` or raise 404."""
    if rule_id < 1 or rule_id > _MAX_PG_INT32:
        raise ApprovalRuleNotFoundError("finner ikke attesteringsregelen")
    stmt = select(AttesteringRule).where(
        AttesteringRule.id == rule_id, AttesteringRule.company_id == company.id
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    rule = await db.scalar(stmt)
    if rule is None:
        raise ApprovalRuleNotFoundError("finner ikke attesteringsregelen")
    return rule


async def list_rules(db: AsyncSession, company: Company) -> list[RuleView]:
    """List approval rules for ``company`` ordered by priority (lowest first)."""
    rows = list(
        await db.scalars(
            select(AttesteringRule)
            .where(AttesteringRule.company_id == company.id)
            .order_by(AttesteringRule.priority.asc(), AttesteringRule.id.asc())
        )
    )
    return await _hydrate_rules(db, company, rows)


async def create_rule(
    db: AsyncSession,
    company: Company,
    user: User,
    data: RuleCreateInput,
    *,
    actor_role: OrganizationRole,
) -> RuleView:
    """Create a new approval rule for ``company``."""
    _require_manage_rules(actor_role)
    _require_owner_for_owner_rule(actor_role, data.required_role)
    # Serialize company rule mutations under Company FOR UPDATE so concurrent
    # admin/owner edits cannot race past _assert_not_outranking_owner_rules.
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    name = _clean_name(data.name)
    priority = _clean_priority(data.priority)
    await _assert_not_outranking_owner_rules(
        db,
        company,
        actor_role=actor_role,
        active=data.active,
        priority=priority,
        document_kind=data.document_kind.value,
    )
    min_amount = _clean_bound(data.min_amount, field="minstebeløp")
    max_amount = _clean_bound(data.max_amount, field="maksbeløp")
    _check_amount_range(min_amount, max_amount)
    await _validate_rule_references(
        db,
        company,
        party_id=data.party_id,
        dimension_value_id=data.dimension_value_id,
        approver_user_id=data.approver_user_id,
        required_role=data.required_role,
    )

    rule = AttesteringRule(
        company_id=company.id,
        name=name,
        priority=priority,
        active=data.active,
        document_kind=data.document_kind.value,
        min_amount=min_amount,
        max_amount=max_amount,
        party_id=data.party_id,
        dimension_value_id=data.dimension_value_id,
        required_role=data.required_role.value,
        approver_user_id=data.approver_user_id,
        require_two_approvers=data.require_two_approvers,
        block_payment_until_approved=data.block_payment_until_approved,
        created_by_user_id=user.id,
    )
    db.add(rule)
    await db.flush()
    return (await _hydrate_rules(db, company, [rule]))[0]


async def update_rule(
    db: AsyncSession,
    company: Company,
    rule_id: int,
    data: RuleUpdateInput,
    *,
    actor_role: OrganizationRole,
) -> RuleView:
    """Update an existing approval rule in ``company``."""
    _require_manage_rules(actor_role)
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    rule = await get_rule_row(db, company=company, rule_id=rule_id, for_update=True)
    _require_owner_for_owner_rule(actor_role, rule.required_role, data.required_role)

    new_priority = _clean_priority(data.priority) if data.priority is not None else rule.priority
    new_active = data.active if data.active is not None else rule.active
    new_document_kind = (
        data.document_kind.value if data.document_kind is not None else rule.document_kind
    )
    await _assert_not_outranking_owner_rules(
        db,
        company,
        actor_role=actor_role,
        active=new_active,
        priority=new_priority,
        document_kind=new_document_kind,
        exclude_rule_id=rule.id,
    )

    if data.name is not None:
        rule.name = _clean_name(data.name)
    if data.priority is not None:
        rule.priority = new_priority
    if data.active is not None:
        rule.active = new_active
    if data.document_kind is not None:
        rule.document_kind = new_document_kind

    new_min = (
        None
        if data.clear_min_amount
        else (
            _clean_bound(data.min_amount, field="minstebeløp")
            if data.min_amount is not None
            else rule.min_amount
        )
    )
    new_max = (
        None
        if data.clear_max_amount
        else (
            _clean_bound(data.max_amount, field="maksbeløp")
            if data.max_amount is not None
            else rule.max_amount
        )
    )
    _check_amount_range(new_min, new_max)
    rule.min_amount = new_min
    rule.max_amount = new_max

    new_party = (
        None
        if data.clear_party_id
        else (data.party_id if data.party_id is not None else rule.party_id)
    )
    new_dim = (
        None
        if data.clear_dimension_value_id
        else (
            data.dimension_value_id
            if data.dimension_value_id is not None
            else rule.dimension_value_id
        )
    )
    new_approver = (
        None
        if data.clear_approver_user_id
        else (data.approver_user_id if data.approver_user_id is not None else rule.approver_user_id)
    )
    effective_required_role = (
        data.required_role
        if data.required_role is not None
        else RequiredApproverRole(rule.required_role)
    )
    await _validate_rule_references(
        db,
        company,
        party_id=new_party,
        dimension_value_id=new_dim,
        approver_user_id=new_approver,
        required_role=effective_required_role,
    )
    rule.party_id = new_party
    rule.dimension_value_id = new_dim
    rule.approver_user_id = new_approver

    if data.required_role is not None:
        rule.required_role = data.required_role.value
    if data.require_two_approvers is not None:
        rule.require_two_approvers = data.require_two_approvers
    if data.block_payment_until_approved is not None:
        rule.block_payment_until_approved = data.block_payment_until_approved

    await db.flush()
    return (await _hydrate_rules(db, company, [rule]))[0]


async def delete_rule(
    db: AsyncSession,
    company: Company,
    rule_id: int,
    *,
    actor_role: OrganizationRole,
) -> None:
    """Delete an approval rule from ``company``. Existing requests keep their history."""
    _require_manage_rules(actor_role)
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    rule = await get_rule_row(db, company=company, rule_id=rule_id, for_update=True)
    _require_owner_for_owner_rule(actor_role, rule.required_role)
    await db.delete(rule)
    await db.flush()


async def load_active_rules(db: AsyncSession, company: Company) -> list[AttesteringRule]:
    """Load all active approval rules for ``company`` ordered by priority."""
    return list(
        await db.scalars(
            select(AttesteringRule)
            .where(
                AttesteringRule.company_id == company.id,
                AttesteringRule.active.is_(True),
            )
            .order_by(AttesteringRule.priority.asc(), AttesteringRule.id.asc())
        )
    )


def match_rules_from_list(
    rules: Sequence[AttesteringRule],
    *,
    document_kind: DocumentKind | str,
    amount: Decimal,
    party_id: int | None = None,
    dimension_value_id: int | None = None,
    dimension_value_ids: Sequence[int] | None = None,
) -> list[AttesteringRule]:
    """Filter preloaded active ``rules`` matching the document in priority order."""
    kind_value = (
        document_kind.value if isinstance(document_kind, DocumentKind) else str(document_kind)
    )
    dim_set: set[int] = set(dimension_value_ids or ())
    if dimension_value_id is not None:
        dim_set.add(dimension_value_id)

    matches: list[AttesteringRule] = []
    for rule in rules:
        if rule.document_kind not in {RuleDocumentKind.ALLE.value, kind_value}:
            continue
        if rule.min_amount is not None and amount < rule.min_amount:
            continue
        if rule.max_amount is not None and amount > rule.max_amount:
            continue
        if rule.party_id is not None and party_id != rule.party_id:
            continue
        if rule.dimension_value_id is not None and rule.dimension_value_id not in dim_set:
            continue
        matches.append(rule)
    return matches


def evaluate_effective_rules_from_list(
    rules: Sequence[AttesteringRule],
    *,
    document_kind: DocumentKind | str,
    amount: Decimal,
    party_id: int | None = None,
    dimension_value_id: int | None = None,
    dimension_value_ids: Sequence[int] | None = None,
) -> EffectiveRuleMatch | None:
    """Compute the strictest union across preloaded active rules matching a document."""
    matches = match_rules_from_list(
        rules,
        document_kind=document_kind,
        amount=amount,
        party_id=party_id,
        dimension_value_id=dimension_value_id,
        dimension_value_ids=dimension_value_ids,
    )
    if not matches:
        return None
    ordered_strict = sorted(matches, key=_rule_strictness_key)
    primary = ordered_strict[0]
    blocking_matches = [r for r in ordered_strict if r.block_payment_until_approved]
    blocking_rule = blocking_matches[0] if blocking_matches else None
    designated_ids = tuple(
        dict.fromkeys(r.approver_user_id for r in ordered_strict if r.approver_user_id is not None)
    )
    return EffectiveRuleMatch(
        primary_rule=primary,
        blocking_rule=blocking_rule,
        required_role=RequiredApproverRole(primary.required_role),
        require_two_approvers=any(r.require_two_approvers for r in ordered_strict),
        block_payment_until_approved=blocking_rule is not None,
        matching_rules=tuple(matches),
        designated_approver_ids=designated_ids,
    )


async def evaluate_effective_rules(
    db: AsyncSession,
    company: Company,
    *,
    document_kind: DocumentKind | str,
    amount: Decimal,
    party_id: int | None = None,
    dimension_value_id: int | None = None,
    dimension_value_ids: Sequence[int] | None = None,
) -> EffectiveRuleMatch | None:
    """Return the strictest union across all active approval rules matching a document.

    Prevents a higher-priority lenient rule (e.g. an admin-created priority-0
    rule with ``block_payment_until_approved=False`` or ``approver_user_id=None``)
    from shadowing a stricter ``OWNER``, payment-blocking, designated-approver,
    or two-approver rule.
    """
    rules = await load_active_rules(db, company)
    return evaluate_effective_rules_from_list(
        rules,
        document_kind=document_kind,
        amount=amount,
        party_id=party_id,
        dimension_value_id=dimension_value_id,
        dimension_value_ids=dimension_value_ids,
    )


async def evaluate_rules(
    db: AsyncSession,
    company: Company,
    *,
    document_kind: DocumentKind | str,
    amount: Decimal,
    party_id: int | None = None,
    dimension_value_id: int | None = None,
    dimension_value_ids: Sequence[int] | None = None,
) -> AttesteringRule | None:
    """Return the strictest active approval rule matching the document, or ``None``."""
    effective = await evaluate_effective_rules(
        db,
        company,
        document_kind=document_kind,
        amount=amount,
        party_id=party_id,
        dimension_value_id=dimension_value_id,
        dimension_value_ids=dimension_value_ids,
    )
    return effective.primary_rule if effective is not None else None

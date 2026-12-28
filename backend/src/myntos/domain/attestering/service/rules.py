"""Approval rule CRUD, role satisfaction checks, and deterministic rule evaluation."""

from __future__ import annotations

from collections.abc import Sequence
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


def _require_owner_for_owner_rule(
    actor_role: OrganizationRole | None,
    *roles: RequiredApproverRole | str | None,
) -> None:
    """Refuse non-owner creation, modification, or deletion of OWNER-only approval rules."""
    if actor_role is None or actor_role is OrganizationRole.OWNER:
        return
    for candidate in roles:
        if candidate is None:
            continue
        val = candidate.value if isinstance(candidate, RequiredApproverRole) else str(candidate)
        if val == RequiredApproverRole.OWNER.value:
            raise ApprovalForbiddenError(
                "bare eier kan opprette, endre eller slette attesteringsregler som krever eier"
            )


async def _active_write_member_ids(db: AsyncSession, company: Company) -> set[int]:
    """Return user IDs of current members of ``company`` who hold ``ledger:write``."""
    rows = await db.execute(
        select(CompanyMembership.user_id, CompanyMembership.role).where(
            CompanyMembership.company_id == company.id
        )
    )
    return {
        int(uid)
        for uid, role in rows.tuples()
        if has_permission(OrganizationRole(role), Permission.LEDGER_WRITE)
    }


async def _validate_rule_references(
    db: AsyncSession,
    company: Company,
    *,
    party_id: int | None,
    dimension_value_id: int | None,
    approver_user_id: int | None,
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
        # Resolve through CompanyMembership strictly inside company.id so no
        # caller can probe whether a user_id exists outside these books.
        membership = await db.scalar(
            select(CompanyMembership).where(
                CompanyMembership.company_id == company.id,
                CompanyMembership.user_id == approver_user_id,
            )
        )
        if membership is None:
            raise InvalidApprovalError("valgt godkjenner er ikke medlem av dette selskapet")
        if not has_permission(membership.role, Permission.LEDGER_WRITE):
            raise InvalidApprovalError(
                "valgt godkjenner har bare lesetilgang (leser eller revisor) og kan ikke attestere"
            )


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


async def get_rule_row(db: AsyncSession, *, company: Company, rule_id: int) -> AttesteringRule:
    """Load one approval rule scoped strictly to ``company.id`` or raise 404."""
    rule = await db.scalar(
        select(AttesteringRule).where(
            AttesteringRule.id == rule_id, AttesteringRule.company_id == company.id
        )
    )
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
    actor_role: OrganizationRole | None = None,
) -> RuleView:
    """Create a new approval rule for ``company``."""
    _require_owner_for_owner_rule(actor_role, data.required_role)
    name = _clean_name(data.name)
    priority = _clean_priority(data.priority)
    min_amount = _clean_bound(data.min_amount, field="minstebeløp")
    max_amount = _clean_bound(data.max_amount, field="maksbeløp")
    _check_amount_range(min_amount, max_amount)
    await _validate_rule_references(
        db,
        company,
        party_id=data.party_id,
        dimension_value_id=data.dimension_value_id,
        approver_user_id=data.approver_user_id,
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
    actor_role: OrganizationRole | None = None,
) -> RuleView:
    """Update an existing approval rule in ``company``."""
    rule = await get_rule_row(db, company=company, rule_id=rule_id)
    _require_owner_for_owner_rule(actor_role, rule.required_role, data.required_role)

    if data.name is not None:
        rule.name = _clean_name(data.name)
    if data.priority is not None:
        rule.priority = _clean_priority(data.priority)
    if data.active is not None:
        rule.active = data.active
    if data.document_kind is not None:
        rule.document_kind = data.document_kind.value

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
    await _validate_rule_references(
        db,
        company,
        party_id=new_party,
        dimension_value_id=new_dim,
        approver_user_id=new_approver,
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
    actor_role: OrganizationRole | None = None,
) -> None:
    """Delete an approval rule from ``company``. Existing requests keep their history."""
    rule = await get_rule_row(db, company=company, rule_id=rule_id)
    _require_owner_for_owner_rule(actor_role, rule.required_role)
    await db.delete(rule)
    await db.flush()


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
    """Return the first active approval rule matching the document, ordered by priority."""
    kind_value = (
        document_kind.value if isinstance(document_kind, DocumentKind) else str(document_kind)
    )
    dim_set: set[int] = set(dimension_value_ids or ())
    if dimension_value_id is not None:
        dim_set.add(dimension_value_id)

    rules = list(
        await db.scalars(
            select(AttesteringRule)
            .where(
                AttesteringRule.company_id == company.id,
                AttesteringRule.active.is_(True),
            )
            .order_by(AttesteringRule.priority.asc(), AttesteringRule.id.asc())
        )
    )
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
        return rule
    return None

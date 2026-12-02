"""Business logic for purchase and expense approval flows (attestering).

All writes follow Myntos's standard transaction boundary: service functions
flush and never commit, leaving the commit to the request lifecycle.

Key invariants:
- Every lookup is strictly scoped to ``company.id`` (docs/company-isolation.md).
- Rule matching is deterministic: active rules for ``company.id`` are checked
  in ``(priority ASC, id ASC)`` order; the first matching rule wins.
- Two-person approval (``require_two_approvers=True``) enforces strict
  segregation of duties: the same user cannot approve both step 1 and step 2
  (:class:`AlreadyApprovedByUserError`).
- Approving, rejecting, and managing approval rules are human-only actions:
  API/agent keys are refused even at the service layer, while keys with
  ``write`` scope may still submit supplier invoices or travel claims for
  human approval.
- Payment blocking (:func:`assert_supplier_invoice_approved_for_payment`) is a
  fast no-op for companies that have not configured any active rule with
  ``block_payment_until_approved=True``, keeping existing workflows unchanged.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.attestering.errors import (
    AlreadyApprovedByUserError,
    ApprovalConflictError,
    ApprovalForbiddenError,
    ApprovalRequestNotFoundError,
    ApprovalRequiredBeforePaymentError,
    ApprovalRuleNotFoundError,
    InvalidApprovalError,
)
from myntos.domain.attestering.models import (
    AttesteringRequest,
    AttesteringRule,
    AttesteringStep,
    DocumentKind,
    RequestStatus,
    RequiredApproverRole,
    RuleDocumentKind,
    StepAction,
)
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.models import CompanyMembership, OrganizationRole, User
from myntos.domain.ledger import dimensions, parties
from myntos.domain.ledger.models import (
    Company,
    DimensionType,
    DimensionValue,
    Party,
    PartyType,
)
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.leverandor.service import SupplierPaymentState
from myntos.domain.reise import service as reise_service
from myntos.domain.reise.models import ClaimStatus, TravelClaim

MAX_RULE_NAME = 120
MAX_NOTE = 2000
MAX_COMMENT = 2000

OPEN_REQUEST_STATUSES: tuple[str, ...] = (
    RequestStatus.VENTER.value,
    RequestStatus.DELVIS_GODKJENT.value,
)


# --- Input & view dataclasses ----------------------------------------------------


@dataclass(frozen=True)
class RuleCreateInput:
    """Validated input for creating an approval rule."""

    name: str
    priority: int = 100
    active: bool = True
    document_kind: RuleDocumentKind = RuleDocumentKind.ALLE
    min_amount: Decimal | None = None
    max_amount: Decimal | None = None
    party_id: int | None = None
    dimension_value_id: int | None = None
    required_role: RequiredApproverRole = RequiredApproverRole.ADMIN
    approver_user_id: int | None = None
    require_two_approvers: bool = False
    block_payment_until_approved: bool = False


@dataclass(frozen=True)
class RuleUpdateInput:
    """Partial update payload for an approval rule.

    Boolean ``clear_*`` flags distinguish "omit field" from "explicitly set to
    null", so PATCH can clear an optional bound, supplier, dimension or
    designated approver cleanly.
    """

    name: str | None = None
    priority: int | None = None
    active: bool | None = None
    document_kind: RuleDocumentKind | None = None
    min_amount: Decimal | None = None
    clear_min_amount: bool = False
    max_amount: Decimal | None = None
    clear_max_amount: bool = False
    party_id: int | None = None
    clear_party_id: bool = False
    dimension_value_id: int | None = None
    clear_dimension_value_id: bool = False
    required_role: RequiredApproverRole | None = None
    approver_user_id: int | None = None
    clear_approver_user_id: bool = False
    require_two_approvers: bool | None = None
    block_payment_until_approved: bool | None = None


@dataclass(frozen=True)
class RuleView:
    """Hydrated approval rule with supplier, dimension, and actor names."""

    id: int
    company_id: int
    name: str
    priority: int
    active: bool
    document_kind: RuleDocumentKind
    min_amount: Decimal | None
    max_amount: Decimal | None
    party_id: int | None
    party_name: str | None
    dimension_value_id: int | None
    dimension_label: str | None
    required_role: RequiredApproverRole
    approver_user_id: int | None
    approver_name: str | None
    require_two_approvers: bool
    block_payment_until_approved: bool
    created_by_user_id: int | None
    created_by_name: str | None
    created_at: datetime


@dataclass(frozen=True)
class StepView:
    """One recorded human approval or rejection step."""

    id: int
    step_no: int
    action: StepAction
    actor_user_id: int | None
    actor_name: str | None
    comment: str | None
    acted_at: datetime


@dataclass(frozen=True)
class TargetSummary:
    """Summary of the underlying supplier invoice or travel/expense claim."""

    title: str
    document_number: str | None
    counterparty_name: str | None
    due_date: date | None
    document_date: date | None
    document_status: str | None
    claim_type: str | None
    is_credit_note: bool
    exists: bool


@dataclass(frozen=True)
class RequestView:
    """Full approval request view including target summary, steps, and permissions."""

    id: int
    company_id: int
    document_kind: DocumentKind
    document_id: int
    matched_rule_id: int | None
    matched_rule_name: str | None
    required_role: RequiredApproverRole
    approver_user_id: int | None
    approver_name: str | None
    block_payment_until_approved: bool
    amount: Decimal
    status: RequestStatus
    required_approvals: int
    approvals_count: int
    requested_by_user_id: int | None
    requested_by_name: str | None
    requested_at: datetime
    decided_at: datetime | None
    note: str | None
    target: TargetSummary
    steps: list[StepView]
    can_approve: bool
    can_reject: bool
    can_withdraw: bool


# --- Helpers ---------------------------------------------------------------------


def _clean_name(raw: str) -> str:
    cleaned = raw.strip()
    if not cleaned:
        raise InvalidApprovalError("regelnavnet må fylles ut")
    if len(cleaned) > MAX_RULE_NAME:
        raise InvalidApprovalError(f"regelnavnet kan være høyst {MAX_RULE_NAME} tegn")
    return cleaned


def _clean_optional_text(raw: str | None, *, field: str, max_len: int) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_len:
        raise InvalidApprovalError(f"{field} kan være høyst {max_len} tegn")
    return cleaned


def _clean_priority(value: int) -> int:
    if value < 0:
        raise InvalidApprovalError("prioritet kan ikke være negativ")
    return value


def _clean_bound(value: Decimal | None, *, field: str) -> Decimal | None:
    if value is None:
        return None
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -2:
        raise InvalidApprovalError(f"{field} kan ikke ha brøkdeler av et øre")
    if value < ZERO:
        raise InvalidApprovalError(f"{field} kan ikke være negativt")
    return value.quantize(ORE)


def _check_amount_range(min_amount: Decimal | None, max_amount: Decimal | None) -> None:
    if min_amount is not None and max_amount is not None and max_amount < min_amount:
        raise InvalidApprovalError("maksbeløp kan ikke være lavere enn minstebeløp")


def _role_satisfies(role: OrganizationRole, required: RequiredApproverRole) -> bool:
    """Whether ``role`` meets or exceeds ``required`` for approving a request.

    ``viewer`` and ``revisor`` are strictly read-only and never satisfy any
    approval requirement. In Myntos, ``accountant`` and ``member`` both map to
    bookkeeping write access (``Permission.LEDGER_WRITE``), while ``admin``
    requires ``admin``/``owner`` and ``owner`` requires ``owner``.
    """
    if not has_permission(role, Permission.LEDGER_WRITE):
        return False
    if required is RequiredApproverRole.OWNER:
        return role is OrganizationRole.OWNER
    if required is RequiredApproverRole.ADMIN:
        return role in (OrganizationRole.OWNER, OrganizationRole.ADMIN)
    return True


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


async def _user_names(db: AsyncSession, user_ids: Sequence[int | None]) -> dict[int, str]:
    """Resolve ``{user_id: full_name}`` for IDs already read off this company's rows."""
    ids = sorted({uid for uid in user_ids if uid is not None})
    if not ids:
        return {}
    rows = await db.execute(select(User.id, User.full_name).where(User.id.in_(ids)))
    return {int(row[0]): str(row[1]) for row in rows}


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


def _request_query() -> Select[tuple[AttesteringRequest]]:
    return select(AttesteringRequest).options(
        selectinload(AttesteringRequest.matched_rule),
        selectinload(AttesteringRequest.steps),
    )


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


async def get_request_row(
    db: AsyncSession, *, company: Company, request_id: int, for_update: bool = False
) -> AttesteringRequest:
    """Load one approval request scoped strictly to ``company.id`` or raise 404."""
    if for_update:
        locked = await db.scalar(
            select(AttesteringRequest.id)
            .where(
                AttesteringRequest.id == request_id,
                AttesteringRequest.company_id == company.id,
            )
            .with_for_update()
        )
        if locked is None:
            raise ApprovalRequestNotFoundError("finner ikke attesteringsforespørselen")
    req = await db.scalar(
        _request_query().where(
            AttesteringRequest.id == request_id,
            AttesteringRequest.company_id == company.id,
        )
    )
    if req is None:
        raise ApprovalRequestNotFoundError("finner ikke attesteringsforespørselen")
    return req


# --- Rule CRUD -------------------------------------------------------------------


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
) -> RuleView:
    """Create a new approval rule for ``company``."""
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
) -> RuleView:
    """Update an existing approval rule in ``company``."""
    rule = await get_rule_row(db, company=company, rule_id=rule_id)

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


async def delete_rule(db: AsyncSession, company: Company, rule_id: int) -> None:
    """Delete an approval rule from ``company``. Existing requests keep their history."""
    rule = await get_rule_row(db, company=company, rule_id=rule_id)
    await db.delete(rule)
    await db.flush()


# --- Rule evaluation -------------------------------------------------------------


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
        if rule.document_kind != RuleDocumentKind.ALLE.value and rule.document_kind != kind_value:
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


# --- Eligibility & hydration -----------------------------------------------------


def _eligibility_for_rule(
    req: AttesteringRequest,
    *,
    user_id: int,
    role: OrganizationRole,
    active_write_members: set[int],
) -> tuple[bool, str | None]:
    """Return ``(eligible, refusal_reason)`` for a human user on ``req``.

    Does not check ``already_approved`` (handled separately so the caller gets
    the specific :class:`AlreadyApprovedByUserError` 409).
    """
    if not has_permission(role, Permission.LEDGER_WRITE):
        return False, "rollen din har bare lesetilgang og kan ikke attestere dokumenter"

    rule = req.matched_rule
    required_role = (
        RequiredApproverRole(rule.required_role) if rule is not None else RequiredApproverRole.ADMIN
    )
    designated_id = rule.approver_user_id if rule is not None else None
    approved_actors = {
        step.actor_user_id
        for step in req.steps
        if step.action == StepAction.GODKJENT.value and step.actor_user_id is not None
    }

    if designated_id is not None:
        if designated_id in active_write_members:
            if req.required_approvals == 1:
                if user_id == designated_id:
                    return True, None
                return (
                    False,
                    "denne regelen krever godkjenning fra den bestemte godkjenneren som er valgt",
                )
            # Two-person approval with a designated approver: the designated
            # person must approve one of the two steps, and another member who
            # satisfies required_role approves the other step.
            if req.approvals_count == 0:
                if user_id == designated_id or _role_satisfies(role, required_role):
                    return True, None
                return (
                    False,
                    "du har ikke tilstrekkelig rolle eller er ikke valgt godkjenner for "
                    "denne regelen",
                )
            # Step 2 of 2:
            if designated_id in approved_actors:
                if _role_satisfies(role, required_role):
                    return True, None
                return (
                    False,
                    f"trinn to krever rollen «{required_role.value}» eller høyere",
                )
            if user_id == designated_id:
                return True, None
            return (
                False,
                "trinn to krever godkjenning fra den bestemte godkjenneren i regelen",
            )
        # Fallback when the designated approver left the company or lost write access:
        # an owner or admin can always complete the approval so bills never get stuck.
        if has_permission(role, Permission.ORGANIZATION_MANAGE):
            return True, None
        return (
            False,
            "valgt godkjenner har ikke lenger tilgang til selskapet; bare administrator eller eier "
            "kan godkjenne som reserve",
        )

    if _role_satisfies(role, required_role):
        return True, None
    return False, f"denne attesteringen krever rollen «{required_role.value}» eller høyere"


async def _load_targets(
    db: AsyncSession, company: Company, requests: Sequence[AttesteringRequest]
) -> dict[tuple[str, int], TargetSummary]:
    """Batch-load target summaries for supplier invoices and travel claims inside ``company``."""
    inv_ids = sorted(
        {r.document_id for r in requests if r.document_kind == DocumentKind.LEVERANDORFAKTURA.value}
    )
    claim_ids = sorted(
        {r.document_id for r in requests if r.document_kind == DocumentKind.REISE.value}
    )

    result: dict[tuple[str, int], TargetSummary] = {}

    if inv_ids:
        invoices = list(
            await db.scalars(
                select(SupplierInvoice)
                .options(selectinload(SupplierInvoice.party))
                .where(
                    SupplierInvoice.company_id == company.id,
                    SupplierInvoice.id.in_(inv_ids),
                )
            )
        )
        settled = await leverandor_service.settlements(db, company=company, invoices=invoices)
        for inv in invoices:
            st = settled[inv.id]
            result[(DocumentKind.LEVERANDORFAKTURA.value, inv.id)] = TargetSummary(
                title=inv.description,
                document_number=inv.invoice_number,
                counterparty_name=inv.party.name,
                due_date=inv.due_date,
                document_date=inv.invoice_date,
                document_status=st.payment_state.value,
                claim_type=None,
                is_credit_note=inv.is_credit_note,
                exists=True,
            )

    if claim_ids:
        claims = list(
            await db.scalars(
                select(TravelClaim)
                .options(selectinload(TravelClaim.items))
                .where(
                    TravelClaim.company_id == company.id,
                    TravelClaim.id.in_(claim_ids),
                )
            )
        )
        for claim in claims:
            first_date = (
                min((item.occurred_on for item in claim.items), default=None)
                if claim.items
                else None
            )
            result[(DocumentKind.REISE.value, claim.id)] = TargetSummary(
                title=claim.title,
                document_number=f"#{claim.claim_number}",
                counterparty_name=claim.claimant_name,
                due_date=None,
                document_date=first_date,
                document_status=claim.status,
                claim_type=claim.claim_type,
                is_credit_note=False,
                exists=True,
            )

    return result


async def _hydrate_requests(
    db: AsyncSession,
    company: Company,
    requests: Sequence[AttesteringRequest],
    *,
    user: User,
    role: OrganizationRole,
    is_agent_key: bool = False,
) -> list[RequestView]:
    if not requests:
        return []

    user_ids: list[int | None] = []
    for req in requests:
        user_ids.append(req.requested_by_user_id)
        if req.matched_rule is not None:
            user_ids.append(req.matched_rule.approver_user_id)
        for step in req.steps:
            user_ids.append(step.actor_user_id)

    user_map = await _user_names(db, user_ids)
    active_write_members = await _active_write_member_ids(db, company)
    targets = await _load_targets(db, company, requests)

    views: list[RequestView] = []
    for req in requests:
        rule = req.matched_rule
        required_role = (
            RequiredApproverRole(rule.required_role)
            if rule is not None
            else RequiredApproverRole.ADMIN
        )
        approver_id = rule.approver_user_id if rule is not None else None
        is_open = req.status in OPEN_REQUEST_STATUSES

        approved_actors = {
            s.actor_user_id
            for s in req.steps
            if s.action == StepAction.GODKJENT.value and s.actor_user_id is not None
        }
        already_approved = user.id in approved_actors

        if is_open:
            eligible, _ = _eligibility_for_rule(
                req,
                user_id=user.id,
                role=role,
                active_write_members=active_write_members,
            )
            can_approve = (not is_agent_key) and (not already_approved) and eligible
            can_reject = (
                (not is_agent_key)
                and has_permission(role, Permission.LEDGER_WRITE)
                and (eligible or has_permission(role, Permission.ORGANIZATION_MANAGE))
            )
            can_withdraw = has_permission(role, Permission.LEDGER_WRITE) and (
                req.requested_by_user_id == user.id
                or has_permission(role, Permission.ORGANIZATION_MANAGE)
            )
        else:
            can_approve = False
            can_reject = False
            can_withdraw = False

        target = targets.get(
            (req.document_kind, req.document_id),
            TargetSummary(
                title=f"Dokument #{req.document_id}",
                document_number=None,
                counterparty_name=None,
                due_date=None,
                document_date=None,
                document_status=None,
                claim_type=None,
                is_credit_note=False,
                exists=False,
            ),
        )

        views.append(
            RequestView(
                id=req.id,
                company_id=req.company_id,
                document_kind=DocumentKind(req.document_kind),
                document_id=req.document_id,
                matched_rule_id=req.matched_rule_id,
                matched_rule_name=rule.name if rule is not None else None,
                required_role=required_role,
                approver_user_id=approver_id,
                approver_name=user_map.get(approver_id) if approver_id is not None else None,
                block_payment_until_approved=(
                    bool(rule.block_payment_until_approved) if rule is not None else False
                ),
                amount=req.amount,
                status=RequestStatus(req.status),
                required_approvals=req.required_approvals,
                approvals_count=req.approvals_count,
                requested_by_user_id=req.requested_by_user_id,
                requested_by_name=(
                    user_map.get(req.requested_by_user_id)
                    if req.requested_by_user_id is not None
                    else None
                ),
                requested_at=req.requested_at,
                decided_at=req.decided_at,
                note=req.note,
                target=target,
                steps=[
                    StepView(
                        id=step.id,
                        step_no=step.step_no,
                        action=StepAction(step.action),
                        actor_user_id=step.actor_user_id,
                        actor_name=(
                            user_map.get(step.actor_user_id)
                            if step.actor_user_id is not None
                            else None
                        ),
                        comment=step.comment,
                        acted_at=step.acted_at,
                    )
                    for step in sorted(req.steps, key=lambda s: s.step_no)
                ],
                can_approve=can_approve,
                can_reject=can_reject,
                can_withdraw=can_withdraw,
            )
        )
    return views


# --- Request workflows -----------------------------------------------------------


async def list_requests(
    db: AsyncSession,
    company: Company,
    *,
    user: User,
    role: OrganizationRole,
    status: RequestStatus | None = None,
    document_kind: DocumentKind | None = None,
    mine_only: bool = False,
    is_agent_key: bool = False,
    limit: int = 200,
) -> list[RequestView]:
    """List approval requests for ``company`` with target summaries and step history."""
    bounded = max(1, min(limit, 500))
    query = _request_query().where(AttesteringRequest.company_id == company.id)
    if status is not None:
        query = query.where(AttesteringRequest.status == status.value)
    if document_kind is not None:
        query = query.where(AttesteringRequest.document_kind == document_kind.value)

    rows = list(
        await db.scalars(
            query.order_by(
                AttesteringRequest.requested_at.desc(), AttesteringRequest.id.desc()
            ).limit(bounded)
        )
    )
    views = await _hydrate_requests(
        db, company, rows, user=user, role=role, is_agent_key=is_agent_key
    )
    if mine_only:
        views = [
            view
            for view in views
            if view.can_approve
            or view.approver_user_id == user.id
            or view.requested_by_user_id == user.id
            or any(step.actor_user_id == user.id for step in view.steps)
        ]
    return views


async def get_request(
    db: AsyncSession,
    company: Company,
    request_id: int,
    *,
    user: User,
    role: OrganizationRole,
    is_agent_key: bool = False,
) -> RequestView:
    """Return one hydrated approval request scoped to ``company``, or raise 404."""
    req = await get_request_row(db, company=company, request_id=request_id)
    return (
        await _hydrate_requests(db, company, [req], user=user, role=role, is_agent_key=is_agent_key)
    )[0]


async def submit_for_approval(
    db: AsyncSession,
    company: Company,
    user: User,
    *,
    document_kind: DocumentKind,
    document_id: int,
    note: str | None = None,
    role: OrganizationRole = OrganizationRole.MEMBER,
    is_agent_key: bool = False,
) -> RequestView:
    """Submit a supplier invoice or travel claim in ``company`` for human approval."""
    cleaned_note = _clean_optional_text(note, field="merknad", max_len=MAX_NOTE)

    party_id: int | None = None
    dim_ids: list[int] = []
    if document_kind is DocumentKind.LEVERANDORFAKTURA:
        # Lock target row so concurrent submissions cannot create duplicate active workflows.
        await db.execute(
            select(SupplierInvoice.id)
            .where(SupplierInvoice.id == document_id, SupplierInvoice.company_id == company.id)
            .with_for_update()
        )
        invoice = await leverandor_service.get_supplier_invoice(
            db, company=company, supplier_invoice_id=document_id
        )
        settlement = await leverandor_service.settlement_of(db, company=company, invoice=invoice)
        if settlement.payment_state is SupplierPaymentState.REVERSERT:
            raise ApprovalConflictError(
                "en reversert leverandørfaktura kan ikke sendes til attestering"
            )
        # Always evaluate NOK approval thresholds against the effective NOK gross
        # amount, never raw foreign currency face value.
        amount = leverandor_service.effective_nok_gross(invoice)
        party_id = invoice.party_id
        dim_ids = sorted(
            {
                dim_id
                for line in leverandor_service.lines_of(invoice)
                for dim_id in line.dimension_value_ids
            }
        )
    else:
        await db.execute(
            select(TravelClaim.id)
            .where(TravelClaim.id == document_id, TravelClaim.company_id == company.id)
            .with_for_update()
        )
        claim = await reise_service.get_claim_row(db, company=company, claim_id=document_id)
        if claim.status == ClaimStatus.REVERSERT.value:
            raise ApprovalConflictError(
                "en reversert reiseregning eller kjørebok kan ikke sendes til attestering"
            )
        amount = claim.total_amount

    existing = await db.scalar(
        select(AttesteringRequest)
        .where(
            AttesteringRequest.company_id == company.id,
            AttesteringRequest.document_kind == document_kind.value,
            AttesteringRequest.document_id == document_id,
            AttesteringRequest.status.in_(
                (
                    RequestStatus.VENTER.value,
                    RequestStatus.DELVIS_GODKJENT.value,
                    RequestStatus.GODKJENT.value,
                )
            ),
        )
        .limit(1)
    )
    if existing is not None:
        if existing.status == RequestStatus.GODKJENT.value:
            raise ApprovalConflictError("dokumentet er allerede attestert og godkjent")
        raise ApprovalConflictError(
            "det finnes allerede en aktiv attesteringsforespørsel for dette dokumentet"
        )

    matched = await evaluate_rules(
        db,
        company,
        document_kind=document_kind,
        amount=amount,
        party_id=party_id,
        dimension_value_ids=dim_ids,
    )
    required_approvals = 2 if (matched is not None and matched.require_two_approvers) else 1

    req = AttesteringRequest(
        company_id=company.id,
        document_kind=document_kind.value,
        document_id=document_id,
        matched_rule_id=matched.id if matched is not None else None,
        amount=amount,
        status=RequestStatus.VENTER.value,
        required_approvals=required_approvals,
        approvals_count=0,
        requested_by_user_id=user.id,
        note=cleaned_note,
    )
    db.add(req)
    await db.flush()

    loaded = await get_request_row(db, company=company, request_id=req.id)
    return (
        await _hydrate_requests(
            db, company, [loaded], user=user, role=role, is_agent_key=is_agent_key
        )
    )[0]


async def approve_request(
    db: AsyncSession,
    company: Company,
    user: User,
    request_id: int,
    *,
    comment: str | None = None,
    role: OrganizationRole | None = None,
    is_agent_key: bool = False,
) -> RequestView:
    """Record a human approval step; completes the request on the final required step."""
    if is_agent_key:
        raise ApprovalForbiddenError(
            "attestering kan bare utføres av en innlogget person, ikke med en API-nøkkel"
        )

    cleaned_comment = _clean_optional_text(comment, field="kommentar", max_len=MAX_COMMENT)
    req = await get_request_row(db, company=company, request_id=request_id, for_update=True)

    if req.status not in OPEN_REQUEST_STATUSES:
        raise ApprovalConflictError("attesteringsforespørselen er allerede ferdigbehandlet")

    effective_role = role
    if effective_role is None:
        membership = await db.scalar(
            select(CompanyMembership).where(
                CompanyMembership.company_id == company.id,
                CompanyMembership.user_id == user.id,
            )
        )
        if membership is None:
            raise ApprovalForbiddenError("du er ikke medlem av dette selskapet")
        effective_role = membership.role

    if any(
        step.action == StepAction.GODKJENT.value and step.actor_user_id == user.id
        for step in req.steps
    ):
        raise AlreadyApprovedByUserError(
            "du har allerede godkjent trinn 1. Ved to-trinns attestering må en annen godkjenner "
            "utføre trinn 2"
        )

    active_write_members = await _active_write_member_ids(db, company)
    eligible, refusal = _eligibility_for_rule(
        req,
        user_id=user.id,
        role=effective_role,
        active_write_members=active_write_members,
    )
    if not eligible:
        raise ApprovalForbiddenError(refusal or "du har ikke tilgang til å godkjenne dette kravet")

    # Segregation of Duties (SEC-14): forbid self-approval whenever enough
    # independent eligible approvers exist in the company to satisfy the remaining
    # approval steps (solo-owner / two-admin 2-step companies are not deadlocked).
    originator_ids: set[int] = set()
    if req.requested_by_user_id is not None:
        originator_ids.add(req.requested_by_user_id)
    if req.document_kind == DocumentKind.REISE.value:
        claim_check = await db.scalar(
            select(TravelClaim).where(
                TravelClaim.id == req.document_id, TravelClaim.company_id == company.id
            )
        )
        if claim_check is not None:
            if claim_check.created_by_user_id is not None:
                originator_ids.add(claim_check.created_by_user_id)
            if claim_check.employee_id is not None:
                from myntos.domain.lonn.models import Employee

                emp_uid = await db.scalar(
                    select(Employee.user_id).where(
                        Employee.id == claim_check.employee_id,
                        Employee.company_id == company.id,
                    )
                )
                if emp_uid is not None:
                    originator_ids.add(emp_uid)

    if user.id in originator_ids:
        approved_actors = {
            s.actor_user_id
            for s in req.steps
            if s.action == StepAction.GODKJENT.value and s.actor_user_id is not None
        }
        other_members = list(
            await db.scalars(
                select(CompanyMembership)
                .join(User, User.id == CompanyMembership.user_id)
                .where(
                    CompanyMembership.company_id == company.id,
                    CompanyMembership.user_id != user.id,
                    User.is_active.is_(True),
                    User.deleted_at.is_(None),
                )
            )
        )
        other_eligible_count = sum(
            1
            for m in other_members
            if m.user_id not in approved_actors
            and m.user_id not in originator_ids
            and _eligibility_for_rule(
                req,
                user_id=m.user_id,
                role=m.role,
                active_write_members=active_write_members,
            )[0]
        )
        remaining_steps = max(1, req.required_approvals - len(approved_actors))
        if other_eligible_count >= remaining_steps:
            raise ApprovalForbiddenError(
                "du kan ikke godkjenne din egen forespørsel eller eget utlegg når selskapet har "
                "en annen godkjenner"
            )

    now = utc_now()
    next_step = req.approvals_count + 1
    step = AttesteringStep(
        company_id=company.id,
        request_id=req.id,
        step_no=next_step,
        action=StepAction.GODKJENT.value,
        actor_user_id=user.id,
        comment=cleaned_comment,
        acted_at=now,
    )
    db.add(step)
    req.steps.append(step)
    req.approvals_count = next_step

    if req.approvals_count >= req.required_approvals:
        req.status = RequestStatus.GODKJENT.value
        req.decided_at = now
        if req.document_kind == DocumentKind.REISE.value:
            claim = await db.scalar(
                select(TravelClaim).where(
                    TravelClaim.id == req.document_id,
                    TravelClaim.company_id == company.id,
                )
            )
            if claim is not None and claim.status == ClaimStatus.UTKAST.value:
                if claim.total_amount != req.amount:
                    raise ApprovalConflictError(
                        "beløpet på reiseregningen har endret seg etter innsending til "
                        "attestering. Trekk tilbake og send inn kravet på nytt"
                    )
                await reise_service.approve_claim(
                    db,
                    company=company,
                    claim_id=claim.id,
                    approved_by_user_id=user.id,
                    _via_attestering=True,
                )
    else:
        req.status = RequestStatus.DELVIS_GODKJENT.value

    await db.flush()
    loaded = await get_request_row(db, company=company, request_id=req.id)
    return (
        await _hydrate_requests(
            db, company, [loaded], user=user, role=effective_role, is_agent_key=False
        )
    )[0]


async def reject_request(
    db: AsyncSession,
    company: Company,
    user: User,
    request_id: int,
    *,
    comment: str,
    role: OrganizationRole | None = None,
    is_agent_key: bool = False,
) -> RequestView:
    """Reject an open approval request with a mandatory written reason."""
    if is_agent_key:
        raise ApprovalForbiddenError(
            "avvisning av attestering kan bare utføres av en innlogget person, "
            "ikke med en API-nøkkel"
        )

    cleaned_comment = _clean_optional_text(comment, field="begrunnelse", max_len=MAX_COMMENT)
    if cleaned_comment is None:
        raise InvalidApprovalError("du må skrive en begrunnelse når du avviser en attestering")

    req = await get_request_row(db, company=company, request_id=request_id, for_update=True)
    if req.status not in OPEN_REQUEST_STATUSES:
        raise ApprovalConflictError("attesteringsforespørselen er allerede ferdigbehandlet")

    effective_role = role
    if effective_role is None:
        membership = await db.scalar(
            select(CompanyMembership).where(
                CompanyMembership.company_id == company.id,
                CompanyMembership.user_id == user.id,
            )
        )
        if membership is None:
            raise ApprovalForbiddenError("du er ikke medlem av dette selskapet")
        effective_role = membership.role

    if not has_permission(effective_role, Permission.LEDGER_WRITE):
        raise ApprovalForbiddenError(
            "rollen din har bare lesetilgang og kan ikke avvise attesteringer"
        )

    active_write_members = await _active_write_member_ids(db, company)
    eligible, refusal = _eligibility_for_rule(
        req,
        user_id=user.id,
        role=effective_role,
        active_write_members=active_write_members,
    )
    if not eligible and not has_permission(effective_role, Permission.ORGANIZATION_MANAGE):
        raise ApprovalForbiddenError(
            refusal or "du har ikke tilgang til å avvise denne forespørselen"
        )

    now = utc_now()
    step = AttesteringStep(
        company_id=company.id,
        request_id=req.id,
        step_no=req.approvals_count + 1,
        action=StepAction.AVVIST.value,
        actor_user_id=user.id,
        comment=cleaned_comment,
        acted_at=now,
    )
    db.add(step)
    req.steps.append(step)
    req.status = RequestStatus.AVVIST.value
    req.decided_at = now
    await db.flush()

    loaded = await get_request_row(db, company=company, request_id=req.id)
    return (
        await _hydrate_requests(
            db, company, [loaded], user=user, role=effective_role, is_agent_key=False
        )
    )[0]


async def withdraw_request(
    db: AsyncSession,
    company: Company,
    user: User,
    request_id: int,
    *,
    role: OrganizationRole | None = None,
    is_agent_key: bool = False,
) -> RequestView:
    """Withdraw an open approval request (requester or admin/owner)."""
    req = await get_request_row(db, company=company, request_id=request_id, for_update=True)
    if req.status not in OPEN_REQUEST_STATUSES:
        raise ApprovalConflictError("bare åpne attesteringsforespørsler kan trekkes tilbake")

    effective_role = role
    if effective_role is None:
        membership = await db.scalar(
            select(CompanyMembership).where(
                CompanyMembership.company_id == company.id,
                CompanyMembership.user_id == user.id,
            )
        )
        if membership is None:
            raise ApprovalForbiddenError("du er ikke medlem av dette selskapet")
        effective_role = membership.role

    if not has_permission(effective_role, Permission.LEDGER_WRITE):
        raise ApprovalForbiddenError("du har bare lesetilgang og kan ikke trekke forespørselen")

    if req.requested_by_user_id != user.id and not has_permission(
        effective_role, Permission.ORGANIZATION_MANAGE
    ):
        raise ApprovalForbiddenError(
            "bare den som sendte forespørselen, eller en administrator eller eier, "
            "kan trekke den tilbake"
        )

    req.status = RequestStatus.TRUKKET.value
    req.decided_at = utc_now()
    await db.flush()

    loaded = await get_request_row(db, company=company, request_id=req.id)
    return (
        await _hydrate_requests(
            db, company, [loaded], user=user, role=effective_role, is_agent_key=is_agent_key
        )
    )[0]


# --- Payment blocking hook -------------------------------------------------------


async def assert_supplier_invoice_approved_for_payment(
    db: AsyncSession,
    company: Company,
    invoice: SupplierInvoice,
) -> None:
    """Refuse paying ``invoice`` when an active blocking rule matches without approval.

    Fast no-op when ``company`` has no active rule with
    ``block_payment_until_approved=True`` for supplier invoices, so existing
    companies and tests incur minimal overhead and zero behaviour change.
    """
    if invoice.is_credit_note:
        return

    has_blocking_rule = await db.scalar(
        select(AttesteringRule.id)
        .where(
            AttesteringRule.company_id == company.id,
            AttesteringRule.active.is_(True),
            AttesteringRule.block_payment_until_approved.is_(True),
            AttesteringRule.document_kind.in_(
                (RuleDocumentKind.ALLE.value, RuleDocumentKind.LEVERANDORFAKTURA.value)
            ),
        )
        .limit(1)
    )
    if has_blocking_rule is None:
        return

    dim_ids = sorted(
        {
            dim_id
            for line in leverandor_service.lines_of(invoice)
            for dim_id in line.dimension_value_ids
        }
    )
    matched = await evaluate_rules(
        db,
        company,
        document_kind=DocumentKind.LEVERANDORFAKTURA,
        amount=leverandor_service.effective_nok_gross(invoice),
        party_id=invoice.party_id,
        dimension_value_ids=dim_ids,
    )
    if matched is None or not matched.block_payment_until_approved:
        return

    approved = await db.scalar(
        select(AttesteringRequest.id)
        .where(
            AttesteringRequest.company_id == company.id,
            AttesteringRequest.document_kind == DocumentKind.LEVERANDORFAKTURA.value,
            AttesteringRequest.document_id == invoice.id,
            AttesteringRequest.status == RequestStatus.GODKJENT.value,
        )
        .limit(1)
    )
    if approved is None:
        raise ApprovalRequiredBeforePaymentError(
            f"leverandørfaktura {invoice.invoice_number} krever godkjent attestering før betaling "
            f"(regel «{matched.name}»). Send fakturaen til attestering og få den godkjent først"
        )


async def active_rule_for_travel_claim(
    db: AsyncSession,
    company: Company,
    claim: TravelClaim,
) -> AttesteringRule | None:
    """Return the active matching ``AttesteringRule`` for ``claim``, or ``None`` (SEC-05)."""
    has_rule = await db.scalar(
        select(AttesteringRule.id)
        .where(
            AttesteringRule.company_id == company.id,
            AttesteringRule.active.is_(True),
            AttesteringRule.document_kind.in_(
                (RuleDocumentKind.ALLE.value, RuleDocumentKind.REISE.value)
            ),
        )
        .limit(1)
    )
    if has_rule is None:
        return None
    return await evaluate_rules(
        db,
        company,
        document_kind=DocumentKind.REISE,
        amount=claim.total_amount,
    )


async def assert_travel_claim_approved_for_booking_or_payout(
    db: AsyncSession,
    company: Company,
    claim: TravelClaim,
) -> None:
    """Refuse booking/payout/payroll when an active rule requires attestering (SEC-05)."""
    matched = await active_rule_for_travel_claim(db, company, claim)
    if matched is None:
        return
    approved = await db.scalar(
        select(AttesteringRequest.id)
        .where(
            AttesteringRequest.company_id == company.id,
            AttesteringRequest.document_kind == DocumentKind.REISE.value,
            AttesteringRequest.document_id == claim.id,
            AttesteringRequest.status == RequestStatus.GODKJENT.value,
            AttesteringRequest.amount == claim.total_amount,
        )
        .limit(1)
    )
    if approved is None:
        raise ApprovalRequiredBeforePaymentError(
            f"krav nr. {claim.claim_number} krever godkjent attestering før bokføring eller "
            f"utbetaling (regel «{matched.name}»). Send kravet til attestering og få det "
            "godkjent først"
        )

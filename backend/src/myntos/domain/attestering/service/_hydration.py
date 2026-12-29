"""Batch target loading and RequestView hydration for attestering queues."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.attestering.models import (
    AttesteringRequest,
    DocumentKind,
    RequestStatus,
    RequiredApproverRole,
    StepAction,
)
from myntos.domain.attestering.service.eligibility import (
    actor_eligible_for_rules,
    effective_rules_list,
)
from myntos.domain.attestering.service.rules import (
    EffectiveRuleMatch,
    _active_member_roles,
    evaluate_effective_rules_from_list,
    load_active_rules,
)
from myntos.domain.attestering.service.types import (
    OPEN_REQUEST_STATUSES,
    RequestView,
    StepView,
    TargetSummary,
)
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.models import OrganizationRole, User
from myntos.domain.ledger import dimensions
from myntos.domain.ledger.lookups import user_names_by_id as _user_names
from myntos.domain.ledger.models import Company, Transaction, TransactionLine
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.reise.models import TravelClaim


def _eligibility_for_rule(
    req: AttesteringRequest,
    *,
    user_id: int,
    role: OrganizationRole,
    active_member_roles: Mapping[int, OrganizationRole] | None = None,
    effective_rules: EffectiveRuleMatch | None = None,
) -> tuple[bool, str | None]:
    """Return ``(eligible, refusal_reason)`` for a human user on ``req``.

    Does not check ``already_approved`` (handled separately so the caller gets
    the specific :class:`AlreadyApprovedByUserError` 409).
    """
    resolved_roles: Mapping[int, OrganizationRole] = (
        active_member_roles if active_member_roles is not None else {}
    )
    approved_actors = {
        step.actor_user_id
        for step in req.steps
        if step.action == StepAction.GODKJENT.value and step.actor_user_id is not None
    }
    policy_rules = effective_rules_list(effective_rules, req.matched_rule)
    return actor_eligible_for_rules(
        policy_rules,
        user_id=user_id,
        role=role,
        approved_actors=approved_actors,
        active_member_roles=resolved_roles,
        min_required_approvals=req.required_approvals,
    )


async def _load_targets(
    db: AsyncSession, company: Company, requests: Sequence[AttesteringRequest]
) -> tuple[
    dict[tuple[str, int], TargetSummary],
    dict[tuple[str, int], tuple[Decimal, int | None, tuple[int, ...]]],
]:
    """Batch-load target summaries and effective-rule inputs inside ``company``."""
    inv_ids = sorted(
        {r.document_id for r in requests if r.document_kind == DocumentKind.LEVERANDORFAKTURA.value}
    )
    claim_ids = sorted(
        {r.document_id for r in requests if r.document_kind == DocumentKind.REISE.value}
    )

    result: dict[tuple[str, int], TargetSummary] = {}
    eval_meta: dict[tuple[str, int], tuple[Decimal, int | None, tuple[int, ...]]] = {}

    if inv_ids:
        invoices = list(
            await db.scalars(
                select(SupplierInvoice)
                .options(
                    selectinload(SupplierInvoice.party),
                    selectinload(SupplierInvoice.transaction)
                    .selectinload(Transaction.lines)
                    .selectinload(TransactionLine.analysis),
                )
                .where(
                    SupplierInvoice.company_id == company.id,
                    SupplierInvoice.id.in_(inv_ids),
                )
            )
        )
        settled = await leverandor_service.settlements(db, company=company, invoices=invoices)
        for inv in invoices:
            st = settled[inv.id]
            key = (DocumentKind.LEVERANDORFAKTURA.value, inv.id)
            result[key] = TargetSummary(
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
            dim_ids = tuple(
                sorted(
                    {
                        dim_id
                        for line in (inv.transaction.lines if inv.transaction is not None else ())
                        if line.entry_type is not None
                        for dim_id in dimensions.allocated_ids(line)
                    }
                )
            )
            eval_meta[key] = (leverandor_service.effective_nok_gross(inv), inv.party_id, dim_ids)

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
            key = (DocumentKind.REISE.value, claim.id)
            result[key] = TargetSummary(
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
            eval_meta[key] = (claim.total_amount, None, ())

    return result, eval_meta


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
        user_ids.extend(step.actor_user_id for step in req.steps)

    user_map = await _user_names(db, user_ids)
    active_member_roles = await _active_member_roles(db, company)
    active_rules = await load_active_rules(db, company)
    targets, target_eval_meta = await _load_targets(db, company, requests)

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

        eval_meta = target_eval_meta.get((req.document_kind, req.document_id))
        eval_amount = eval_meta[0] if eval_meta is not None else req.amount
        eval_party_id = eval_meta[1] if eval_meta is not None else None
        eval_dim_ids = eval_meta[2] if eval_meta is not None else ()
        effective_rules = evaluate_effective_rules_from_list(
            active_rules,
            document_kind=DocumentKind(req.document_kind),
            amount=eval_amount,
            party_id=eval_party_id,
            dimension_value_ids=eval_dim_ids,
        )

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
                active_member_roles=active_member_roles,
                effective_rules=effective_rules,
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

        block_payment = (
            bool(effective_rules.block_payment_until_approved)
            if effective_rules is not None
            else (bool(rule.block_payment_until_approved) if rule is not None else False)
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
                block_payment_until_approved=block_payment,
                amount=req.amount,
                approved_bank_account=req.approved_bank_account,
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

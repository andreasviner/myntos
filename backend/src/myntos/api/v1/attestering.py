"""Purchase and expense approval flow (attestering) API endpoints.

Provides configurable per-company approval rules (``/attestering/regler``) and
single- or two-person approval workflows (``/attestering/foresporsler``) for
supplier invoices (``leverandorfaktura``) and travel/expense claims (``reise``).

Security policy (docs/agents-and-api.md rule 5):
- Reading rules and approval requests is ``KEY_READ`` (requires ``ledger:read``).
- Submitting a document for approval and withdrawing an open request are
  ``key_write`` (requires ``ledger:write``), so an AI agent may prepare and
  submit bills for human review.
- Creating, editing, or deleting approval rules (``organization:manage``) and
  approving or rejecting approval requests are strictly **human-only** (no key
  scope declared), preventing any compromised API key from lowering internal
  controls or self-approving a purchase.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Query, Request, Response, status
from pydantic import BaseModel, Field

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_write,
)
from myntos.domain.attestering import service as attestering_service
from myntos.domain.attestering.models import (
    DocumentKind,
    RequestStatus,
    RequiredApproverRole,
    RuleDocumentKind,
    StepAction,
)
from myntos.domain.attestering.service import (
    RequestView,
    RuleCreateInput,
    RuleUpdateInput,
    RuleView,
)
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.errors import PermissionDeniedError
from myntos.domain.identity.models import OrganizationRole
from myntos.domain.notifications import service as notifications_service

router = APIRouter(tags=["attestering"])


# --- Request / response schemas --------------------------------------------------


class CreateRuleRequest(BaseModel):
    """Create a per-company purchase/expense approval rule (attesteringsregel)."""

    name: str = Field(min_length=1, max_length=120)
    priority: int = Field(default=100, ge=0)
    active: bool = True
    document_kind: RuleDocumentKind = RuleDocumentKind.ALLE
    min_amount: Decimal | None = Field(default=None, ge=0)
    max_amount: Decimal | None = Field(default=None, ge=0)
    party_id: int | None = None
    dimension_value_id: int | None = None
    required_role: RequiredApproverRole = RequiredApproverRole.ADMIN
    approver_user_id: int | None = None
    require_two_approvers: bool = False
    block_payment_until_approved: bool = False


class UpdateRuleRequest(BaseModel):
    """Partially update an approval rule. Explicitly pass ``null`` to clear optional filters."""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    priority: int | None = Field(default=None, ge=0)
    active: bool | None = None
    document_kind: RuleDocumentKind | None = None
    min_amount: Decimal | None = Field(default=None, ge=0)
    max_amount: Decimal | None = Field(default=None, ge=0)
    party_id: int | None = None
    dimension_value_id: int | None = None
    required_role: RequiredApproverRole | None = None
    approver_user_id: int | None = None
    require_two_approvers: bool | None = None
    block_payment_until_approved: bool | None = None


class AttesteringRuleResponse(BaseModel):
    """One approval rule configured for this company."""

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


class SubmitApprovalRequest(BaseModel):
    """Submit a supplier invoice or travel/expense claim for human approval."""

    document_kind: DocumentKind
    document_id: int = Field(ge=1)
    note: str | None = Field(default=None, max_length=2000)


class ApproveDecisionRequest(BaseModel):
    """Optional comment attached to a human approval step."""

    comment: str | None = Field(default=None, max_length=2000)


class RejectDecisionRequest(BaseModel):
    """Mandatory written explanation when rejecting an approval request."""

    comment: str = Field(max_length=2000)


class AttesteringStepResponse(BaseModel):
    """One recorded human approval or rejection step."""

    id: int
    step_no: int
    action: StepAction
    actor_user_id: int | None
    actor_name: str | None
    comment: str | None
    acted_at: datetime


class AttesteringTargetResponse(BaseModel):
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


class AttesteringRequestResponse(BaseModel):
    """One approval request with matched rule, target summary, steps, and current-user rights."""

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
    approved_bank_account: str | None = None
    status: RequestStatus
    required_approvals: int
    approvals_count: int
    requested_by_user_id: int | None
    requested_by_name: str | None
    requested_at: datetime
    decided_at: datetime | None
    note: str | None
    target: AttesteringTargetResponse
    steps: list[AttesteringStepResponse]
    can_approve: bool
    can_reject: bool
    can_withdraw: bool


def _rule_response(view: RuleView) -> AttesteringRuleResponse:
    return AttesteringRuleResponse(
        id=view.id,
        company_id=view.company_id,
        name=view.name,
        priority=view.priority,
        active=view.active,
        document_kind=view.document_kind,
        min_amount=view.min_amount,
        max_amount=view.max_amount,
        party_id=view.party_id,
        party_name=view.party_name,
        dimension_value_id=view.dimension_value_id,
        dimension_label=view.dimension_label,
        required_role=view.required_role,
        approver_user_id=view.approver_user_id,
        approver_name=view.approver_name,
        require_two_approvers=view.require_two_approvers,
        block_payment_until_approved=view.block_payment_until_approved,
        created_by_user_id=view.created_by_user_id,
        created_by_name=view.created_by_name,
        created_at=view.created_at,
    )


def _request_response(view: RequestView) -> AttesteringRequestResponse:
    return AttesteringRequestResponse(
        id=view.id,
        company_id=view.company_id,
        document_kind=view.document_kind,
        document_id=view.document_id,
        matched_rule_id=view.matched_rule_id,
        matched_rule_name=view.matched_rule_name,
        required_role=view.required_role,
        approver_user_id=view.approver_user_id,
        approver_name=view.approver_name,
        block_payment_until_approved=view.block_payment_until_approved,
        amount=view.amount,
        approved_bank_account=view.approved_bank_account,
        status=view.status,
        required_approvals=view.required_approvals,
        approvals_count=view.approvals_count,
        requested_by_user_id=view.requested_by_user_id,
        requested_by_name=view.requested_by_name,
        requested_at=view.requested_at,
        decided_at=view.decided_at,
        note=view.note,
        target=AttesteringTargetResponse(
            title=view.target.title,
            document_number=view.target.document_number,
            counterparty_name=view.target.counterparty_name,
            due_date=view.target.due_date,
            document_date=view.target.document_date,
            document_status=view.target.document_status,
            claim_type=view.target.claim_type,
            is_credit_note=view.target.is_credit_note,
            exists=view.target.exists,
        ),
        steps=[
            AttesteringStepResponse(
                id=step.id,
                step_no=step.step_no,
                action=step.action,
                actor_user_id=step.actor_user_id,
                actor_name=step.actor_name,
                comment=step.comment,
                acted_at=step.acted_at,
            )
            for step in view.steps
        ],
        can_approve=view.can_approve,
        can_reject=view.can_reject,
        can_withdraw=view.can_withdraw,
    )


# --- Rule endpoints --------------------------------------------------------------


@router.get(
    "/companies/{company_id}/attestering/regler",
    summary="List approval rules (attesteringsregler)",
    openapi_extra=KEY_READ,
)
async def list_approval_rules(
    context: CurrentCompany,
    db: DbSession,
) -> list[AttesteringRuleResponse]:
    """List the company's purchase and expense approval rules (attesteringsregler).

    Rules are returned ordered by ascending ``priority`` (lower priority runs
    first; ties broken by lowest id). When a supplier invoice
    (``leverandorfaktura``) or travel/expense claim (``reise``) is submitted for
    approval or checked before payment, the first active rule matching document
    kind, amount bounds, supplier ``party_id``, and ``dimension_value_id`` wins.

    Amounts are decimal strings. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rules = await attestering_service.list_rules(db, context.company)
    return [_rule_response(r) for r in rules]


@router.post(
    "/companies/{company_id}/attestering/regler",
    status_code=status.HTTP_201_CREATED,
    summary="Create an approval rule (attesteringsregel)",
)
async def create_approval_rule(
    payload: CreateRuleRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> AttesteringRuleResponse:
    """Create a new purchase/expense approval rule (attesteringsregel) for this company.

    Configure matching criteria (``document_kind``, optional ``min_amount`` and
    ``max_amount``, optional supplier ``party_id``, optional
    ``dimension_value_id``), approver requirements (``required_role`` and
    optional designated ``approver_user_id``), two-person double approval
    (``require_two_approvers``), and payment blocking
    (``block_payment_until_approved``).

    Human-only (closed to API/agent keys): configuring financial approval
    controls requires a signed-in administrator or owner
    (``organization:manage``). Refuses invalid bounds or non-member approvers
    with 422 ``invalid_approval``, and cross-company parties or dimensions with
    404.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    if (
        payload.required_role is RequiredApproverRole.OWNER
        and context.membership.role is not OrganizationRole.OWNER
    ):
        raise PermissionDeniedError("only owners can manage owner-only approval rules")
    rule = await attestering_service.create_rule(
        db,
        context.company,
        user,
        RuleCreateInput(
            name=payload.name,
            priority=payload.priority,
            active=payload.active,
            document_kind=payload.document_kind,
            min_amount=payload.min_amount,
            max_amount=payload.max_amount,
            party_id=payload.party_id,
            dimension_value_id=payload.dimension_value_id,
            required_role=payload.required_role,
            approver_user_id=payload.approver_user_id,
            require_two_approvers=payload.require_two_approvers,
            block_payment_until_approved=payload.block_payment_until_approved,
        ),
    )
    return _rule_response(rule)


@router.patch(
    "/companies/{company_id}/attestering/regler/{attestering_rule_id}",
    summary="Update an approval rule (attesteringsregel)",
)
async def update_approval_rule(
    attestering_rule_id: int,
    payload: UpdateRuleRequest,
    context: CurrentCompany,
    db: DbSession,
) -> AttesteringRuleResponse:
    """Update an existing purchase/expense approval rule (attesteringsregel).

    Only supplied fields are modified. Pass explicit ``null`` for ``min_amount``,
    ``max_amount``, ``party_id``, ``dimension_value_id``, or
    ``approver_user_id`` to clear that filter.

    Human-only (closed to API/agent keys); requires ``organization:manage``.
    Returns 404 ``approval_rule_not_found`` if the rule does not exist in this
    company, or 422 ``invalid_approval`` for invalid ranges or references.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    existing = await attestering_service.get_rule_row(
        db, company=context.company, rule_id=attestering_rule_id
    )
    if (
        existing.required_role == RequiredApproverRole.OWNER.value
        or payload.required_role is RequiredApproverRole.OWNER
    ) and context.membership.role is not OrganizationRole.OWNER:
        raise PermissionDeniedError("only owners can manage owner-only approval rules")
    fields = payload.model_fields_set
    updated = await attestering_service.update_rule(
        db,
        context.company,
        attestering_rule_id,
        RuleUpdateInput(
            name=payload.name,
            priority=payload.priority,
            active=payload.active,
            document_kind=payload.document_kind,
            min_amount=payload.min_amount,
            clear_min_amount="min_amount" in fields and payload.min_amount is None,
            max_amount=payload.max_amount,
            clear_max_amount="max_amount" in fields and payload.max_amount is None,
            party_id=payload.party_id,
            clear_party_id="party_id" in fields and payload.party_id is None,
            dimension_value_id=payload.dimension_value_id,
            clear_dimension_value_id=(
                "dimension_value_id" in fields and payload.dimension_value_id is None
            ),
            required_role=payload.required_role,
            approver_user_id=payload.approver_user_id,
            clear_approver_user_id=(
                "approver_user_id" in fields and payload.approver_user_id is None
            ),
            require_two_approvers=payload.require_two_approvers,
            block_payment_until_approved=payload.block_payment_until_approved,
        ),
    )
    return _rule_response(updated)


@router.delete(
    "/companies/{company_id}/attestering/regler/{attestering_rule_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an approval rule (attesteringsregel)",
)
async def delete_approval_rule(
    attestering_rule_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Delete an approval rule (attesteringsregel) from this company.

    Existing approval requests and their step history remain intact (their
    ``matched_rule_id`` becomes ``null``).

    Human-only (closed to API/agent keys); requires ``organization:manage``.
    Returns 404 ``approval_rule_not_found`` when the rule does not belong to
    this company.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    existing = await attestering_service.get_rule_row(
        db, company=context.company, rule_id=attestering_rule_id
    )
    if (
        existing.required_role == RequiredApproverRole.OWNER.value
        and context.membership.role is not OrganizationRole.OWNER
    ):
        raise PermissionDeniedError("only owners can manage owner-only approval rules")
    await attestering_service.delete_rule(db, context.company, attestering_rule_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Approval request endpoints --------------------------------------------------


@router.get(
    "/companies/{company_id}/attestering/foresporsler",
    summary="List approval requests (attesteringskø)",
    openapi_extra=KEY_READ,
)
async def list_approval_requests(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    status_filter: Annotated[RequestStatus | None, Query(alias="status")] = None,
    document_kind: Annotated[DocumentKind | None, Query()] = None,
    mine_only: Annotated[bool, Query()] = False,
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[AttesteringRequestResponse]:
    """List purchase and expense approval requests (attesteringskø) for this company.

    Each item includes target document details (supplier invoice or travel/expense
    claim), matched rule metadata, recorded approval/rejection steps, and
    ``can_approve`` / ``can_reject`` / ``can_withdraw`` flags for the caller.
    Filter by ``status`` (``venter``, ``delvis_godkjent``, ``godkjent``,
    ``avvist``, ``trukket``), ``document_kind`` (``leverandorfaktura`` or
    ``reise``), and ``mine_only=true``. Paginate with ``limit`` (1-500, default
    200) and ``offset`` (default 0).

    Amounts are decimal strings. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await attestering_service.list_requests(
        db,
        context.company,
        user=user,
        role=context.membership.role,
        status=status_filter,
        document_kind=document_kind,
        mine_only=mine_only,
        is_agent_key=context.agent_key is not None,
        limit=limit,
        offset=offset,
    )
    return [_request_response(item) for item in items]


@router.post(
    "/companies/{company_id}/attestering/foresporsler",
    status_code=status.HTTP_201_CREATED,
    summary="Submit a document for approval (send til attestering)",
    openapi_extra=key_write("sende et dokument til attestering"),
)
async def submit_approval_request(
    payload: SubmitApprovalRequest,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> AttesteringRequestResponse:
    """Submit a supplier invoice or travel/expense claim for human approval (attestering).

    Looks up ``document_id`` inside this company (404 if missing or belonging to
    another company), matches active approval rules in priority order to
    determine whether 1 or 2 distinct human approvers are required (or creates
    an ad-hoc 1-step request when no rule matches), and returns the new request.

    Refuses duplicate active or already-approved requests and reversed documents
    with 409 ``approval_conflict``. Allowed for API keys with ``write`` scope so
    an agent can submit bills for human approval. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    created = await attestering_service.submit_for_approval(
        db,
        context.company,
        user,
        document_kind=payload.document_kind,
        document_id=payload.document_id,
        note=payload.note,
        role=context.membership.role,
        is_agent_key=context.agent_key is not None,
    )
    await notifications_service.schedule_attestering_push(
        db,
        request,
        background,
        company_id=context.company.id,
        request_id=created.id,
        exclude_user_id=user.id,
    )
    return _request_response(created)


@router.get(
    "/companies/{company_id}/attestering/foresporsler/{attestering_request_id}",
    summary="Read one approval request (attesteringsforespørsel)",
    openapi_extra=KEY_READ,
)
async def get_approval_request(
    attestering_request_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> AttesteringRequestResponse:
    """Read one purchase/expense approval request with its target summary and step history.

    Returns 404 ``approval_request_not_found`` if the id does not exist or
    belongs to another company. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    item = await attestering_service.get_request(
        db,
        context.company,
        attestering_request_id,
        user=user,
        role=context.membership.role,
        is_agent_key=context.agent_key is not None,
    )
    return _request_response(item)


@router.post(
    "/companies/{company_id}/attestering/foresporsler/{attestering_request_id}/godkjenn",
    summary="Approve an approval request (godkjenn attestering)",
)
async def approve_approval_request(
    attestering_request_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: ApproveDecisionRequest | None = None,
) -> AttesteringRequestResponse:
    """Approve one step of a pending purchase or expense approval request.

    For single-approval rules, moves status from ``venter`` to ``godkjent``.
    For two-person approval rules (``required_approvals == 2``), the first
    distinct approver moves status to ``delvis_godkjent`` and a second distinct
    user completes it to ``godkjent``; the same person attempting step 2 is
    refused with 409 ``already_approved_by_user``.

    When a travel/expense claim (``reise``) reaches final approval while still
    in ``utkast``, the underlying ``TravelClaim`` is also marked ``godkjent``.

    Human-only (closed to API/agent keys) so an agent cannot self-approve a
    purchase. Returns 403 ``approval_forbidden`` if the caller lacks the
    required role or is not the designated approver, 404
    ``approval_request_not_found`` if missing in this company, and 409
    ``approval_conflict`` if already decided.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    updated = await attestering_service.approve_request(
        db,
        context.company,
        user,
        attestering_request_id,
        comment=payload.comment if payload is not None else None,
        role=context.membership.role,
        is_agent_key=context.agent_key is not None,
    )
    return _request_response(updated)


@router.post(
    "/companies/{company_id}/attestering/foresporsler/{attestering_request_id}/avvis",
    summary="Reject an approval request (avvis attestering)",
)
async def reject_approval_request(
    attestering_request_id: int,
    payload: RejectDecisionRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> AttesteringRequestResponse:
    """Reject an open purchase or expense approval request with a mandatory written reason.

    Records an ``avvist`` step with ``comment`` and moves status to ``avvist``.
    Human-only (closed to API/agent keys). Refuses an empty ``comment`` with
    422 ``invalid_approval``, unauthorized users with 403
    ``approval_forbidden``, already-decided requests with 409
    ``approval_conflict``, and unknown/other-company ids with 404
    ``approval_request_not_found``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    updated = await attestering_service.reject_request(
        db,
        context.company,
        user,
        attestering_request_id,
        comment=payload.comment,
        role=context.membership.role,
        is_agent_key=context.agent_key is not None,
    )
    return _request_response(updated)


@router.post(
    "/companies/{company_id}/attestering/foresporsler/{attestering_request_id}/trekk",
    summary="Withdraw an open approval request (trekk attestering)",
    openapi_extra=key_write("trekke tilbake en attesteringsforespørsel"),
)
async def withdraw_approval_request(
    attestering_request_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> AttesteringRequestResponse:
    """Withdraw an open (``venter`` or ``delvis_godkjent``) approval request.

    Only the user who submitted the request or a company administrator/owner
    may withdraw it (403 ``approval_forbidden`` otherwise). Moving a request to
    ``trukket`` never satisfies a payment-blocking rule; a new request can be
    submitted later. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    updated = await attestering_service.withdraw_request(
        db,
        context.company,
        user,
        attestering_request_id,
        role=context.membership.role,
        is_agent_key=context.agent_key is not None,
    )
    return _request_response(updated)

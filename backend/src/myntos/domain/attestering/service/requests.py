"""Approval request workflow, segregation-of-duties checks, and payment-blocking hooks."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.attestering._guards import (
    active_rule_for_travel_claim as _active_rule_for_travel_claim_impl,
)
from myntos.domain.attestering._guards import (
    assert_supplier_invoice_approved_for_payment as _assert_supplier_invoice_approved_impl,
)
from myntos.domain.attestering._guards import (
    assert_travel_claim_approved_for_booking_or_payout as _assert_travel_claim_approved_impl,
)
from myntos.domain.attestering._guards import (
    normalize_approval_bank_account,
)
from myntos.domain.attestering.errors import (
    AlreadyApprovedByUserError,
    ApprovalConflictError,
    ApprovalForbiddenError,
    ApprovalRequestNotFoundError,
    InvalidApprovalError,
)
from myntos.domain.attestering.models import (
    AttesteringRequest,
    AttesteringRule,
    AttesteringStep,
    DocumentKind,
    RequestStatus,
    RequiredApproverRole,
    StepAction,
)
from myntos.domain.attestering.service.rules import (
    _active_write_member_ids,
    _role_satisfies,
    evaluate_rules,
)
from myntos.domain.attestering.service.types import (
    MAX_COMMENT,
    MAX_NOTE,
    OPEN_REQUEST_STATUSES,
    RequestView,
    StepView,
    TargetSummary,
    _clean_optional_text,
)
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.models import CompanyMembership, OrganizationRole, User
from myntos.domain.ledger.lookups import user_names_by_id as _user_names
from myntos.domain.ledger.models import Company
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.leverandor.service import SupplierPaymentState
from myntos.domain.reise import service as reise_service
from myntos.domain.reise.models import ClaimStatus, TravelClaim


def _request_query() -> Select[tuple[AttesteringRequest]]:
    return select(AttesteringRequest).options(
        selectinload(AttesteringRequest.matched_rule),
        selectinload(AttesteringRequest.steps),
    )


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
            if req.approvals_count == 0:
                if user_id == designated_id or _role_satisfies(role, required_role):
                    return True, None
                return (
                    False,
                    "du har ikke tilstrekkelig rolle eller er ikke valgt godkjenner for "
                    "denne regelen",
                )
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
        user_ids.extend(step.actor_user_id for step in req.steps)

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
    offset: int = 0,
) -> list[RequestView]:
    """List approval requests for ``company`` with target summaries and step history."""
    bounded = max(1, min(limit, 500))
    safe_offset = max(0, offset)
    query = _request_query().where(AttesteringRequest.company_id == company.id)
    if status is not None:
        query = query.where(AttesteringRequest.status == status.value)
    if document_kind is not None:
        query = query.where(AttesteringRequest.document_kind == document_kind.value)

    ordered = query.order_by(AttesteringRequest.requested_at.desc(), AttesteringRequest.id.desc())
    if not mine_only:
        rows = list(await db.scalars(ordered.offset(safe_offset).limit(bounded)))
        return await _hydrate_requests(
            db, company, rows, user=user, role=role, is_agent_key=is_agent_key
        )

    rows = list(await db.scalars(ordered))
    views = await _hydrate_requests(
        db, company, rows, user=user, role=role, is_agent_key=is_agent_key
    )
    mine_views = [
        view
        for view in views
        if view.can_approve
        or user.id in {view.approver_user_id, view.requested_by_user_id}
        or any(step.actor_user_id == user.id for step in view.steps)
    ]
    return mine_views[safe_offset : safe_offset + bounded]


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
    snapshot_bank_account: str | None = None
    if document_kind is DocumentKind.LEVERANDORFAKTURA:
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
        amount = leverandor_service.effective_nok_gross(invoice)
        party_id = invoice.party_id
        snapshot_bank_account = normalize_approval_bank_account(invoice.supplier_bank_account)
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
        .order_by(AttesteringRequest.id.desc())
        .limit(1)
    )
    if existing is not None:
        if existing.status == RequestStatus.GODKJENT.value:
            approved_acct = normalize_approval_bank_account(existing.approved_bank_account)
            if not (
                document_kind is DocumentKind.LEVERANDORFAKTURA
                and snapshot_bank_account is not None
                and approved_acct != snapshot_bank_account
            ):
                raise ApprovalConflictError("dokumentet er allerede attestert og godkjent")
        else:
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
        approved_bank_account=snapshot_bank_account,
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
    if req.document_kind == DocumentKind.LEVERANDORFAKTURA.value:
        inv_creator = await db.scalar(
            select(SupplierInvoice.created_by_user_id).where(
                SupplierInvoice.id == req.document_id,
                SupplierInvoice.company_id == company.id,
            )
        )
        if inv_creator is not None:
            originator_ids.add(inv_creator)
    elif req.document_kind == DocumentKind.REISE.value:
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
        if req.document_kind == DocumentKind.LEVERANDORFAKTURA.value:
            inv = await db.scalar(
                select(SupplierInvoice).where(
                    SupplierInvoice.id == req.document_id,
                    SupplierInvoice.company_id == company.id,
                )
            )
            if inv is not None:
                snap_acct = normalize_approval_bank_account(req.approved_bank_account)
                curr_acct = normalize_approval_bank_account(inv.supplier_bank_account)
                if snap_acct is not None and curr_acct is not None and snap_acct != curr_acct:
                    raise ApprovalConflictError(
                        "kontonummeret på leverandørfakturaen har endret seg etter innsending "
                        "til attestering. Trekk tilbake og send inn fakturaen på nytt"
                    )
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


async def assert_supplier_invoice_approved_for_payment(
    db: AsyncSession,
    company: Company,
    invoice: SupplierInvoice,
    *,
    payment_account: str | None = None,
) -> None:
    """Refuse paying ``invoice`` when an active blocking rule matches without approval."""
    await _assert_supplier_invoice_approved_impl(
        db,
        company,
        invoice,
        payment_account=payment_account,
        evaluate_rules_fn=evaluate_rules,
    )


async def active_rule_for_travel_claim(
    db: AsyncSession,
    company: Company,
    claim: TravelClaim,
) -> AttesteringRule | None:
    """Return the active matching ``AttesteringRule`` for ``claim``, or ``None`` (SEC-05)."""
    return await _active_rule_for_travel_claim_impl(
        db, company, claim, evaluate_rules_fn=evaluate_rules
    )


async def assert_travel_claim_approved_for_booking_or_payout(
    db: AsyncSession,
    company: Company,
    claim: TravelClaim,
) -> None:
    """Refuse booking/payout/payroll when an active rule requires attestering (SEC-05)."""
    await _assert_travel_claim_approved_impl(db, company, claim, evaluate_rules_fn=evaluate_rules)

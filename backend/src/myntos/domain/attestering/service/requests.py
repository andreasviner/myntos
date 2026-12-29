"""Approval request workflow, segregation-of-duties checks, and payment-blocking hooks."""

from __future__ import annotations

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
    StepAction,
)
from myntos.domain.attestering.service._hydration import (
    _eligibility_for_rule,
    _hydrate_requests,
    _load_targets,
)
from myntos.domain.attestering.service.eligibility import (
    effective_rules_list,
    required_approvals_for_rules,
    steps_satisfy_rules,
)
from myntos.domain.attestering.service.rules import (
    _active_member_roles,
    evaluate_effective_rules,
    evaluate_rules,
)
from myntos.domain.attestering.service.types import (
    _MAX_PG_INT32,
    MAX_COMMENT,
    MAX_NOTE,
    OPEN_REQUEST_STATUSES,
    RequestView,
    _clean_optional_text,
)
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.models import CompanyMembership, OrganizationRole, User
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.errors import SupplierInvoiceNotFoundError
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.leverandor.service import SupplierPaymentState
from myntos.domain.reise import service as reise_service
from myntos.domain.reise.errors import TravelClaimNotFoundError
from myntos.domain.reise.models import ClaimStatus, TravelClaim

__all__ = [
    "_eligibility_for_rule",
    "_hydrate_requests",
    "_load_targets",
    "active_rule_for_travel_claim",
    "approve_request",
    "assert_supplier_invoice_approved_for_payment",
    "assert_travel_claim_approved_for_booking_or_payout",
    "get_request",
    "get_request_row",
    "list_requests",
    "reject_request",
    "submit_for_approval",
    "withdraw_request",
]


def _request_query() -> Select[tuple[AttesteringRequest]]:
    return select(AttesteringRequest).options(
        selectinload(AttesteringRequest.matched_rule),
        selectinload(AttesteringRequest.steps),
    )


async def get_request_row(
    db: AsyncSession, *, company: Company, request_id: int, for_update: bool = False
) -> AttesteringRequest:
    """Load one approval request scoped strictly to ``company.id`` or raise 404."""
    if request_id < 1 or request_id > _MAX_PG_INT32:
        raise ApprovalRequestNotFoundError("finner ikke attesteringsforespørselen")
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
    req_stmt = _request_query().where(
        AttesteringRequest.id == request_id,
        AttesteringRequest.company_id == company.id,
    )
    if for_update:
        req_stmt = req_stmt.execution_options(populate_existing=True)
    req = await db.scalar(req_stmt)
    if req is None:
        raise ApprovalRequestNotFoundError("finner ikke attesteringsforespørselen")
    return req


_MINE_SCAN_BATCH = 250
_MINE_SCAN_MAX_ROWS = 2000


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

    mine_views: list[RequestView] = []
    needed_total = safe_offset + bounded
    scanned = 0
    while len(mine_views) < needed_total and scanned < _MINE_SCAN_MAX_ROWS:
        batch_size = min(_MINE_SCAN_BATCH, _MINE_SCAN_MAX_ROWS - scanned)
        batch = list(await db.scalars(ordered.offset(scanned).limit(batch_size)))
        if not batch:
            break
        scanned += len(batch)
        batch_views = await _hydrate_requests(
            db, company, batch, user=user, role=role, is_agent_key=is_agent_key
        )
        for view in batch_views:
            if (
                view.can_approve
                or user.id in {view.approver_user_id, view.requested_by_user_id}
                or any(step.actor_user_id == user.id for step in view.steps)
            ):
                mine_views.append(view)
        if len(batch) < batch_size:
            break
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
        if document_id < 1 or document_id > _MAX_PG_INT32:
            raise SupplierInvoiceNotFoundError("finner ikke leverandørfakturaen")
        await db.execute(
            select(SupplierInvoice.id)
            .where(SupplierInvoice.id == document_id, SupplierInvoice.company_id == company.id)
            .with_for_update()
        )
        invoice = await leverandor_service.get_supplier_invoice(
            db, company=company, supplier_invoice_id=document_id, populate_existing=True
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
        if document_id < 1 or document_id > _MAX_PG_INT32:
            raise TravelClaimNotFoundError("finner ikke reiseregningen eller kjøreboken")
        await db.execute(
            select(TravelClaim.id)
            .where(TravelClaim.id == document_id, TravelClaim.company_id == company.id)
            .with_for_update()
        )
        claim = await reise_service.get_claim_row(
            db, company=company, claim_id=document_id, for_update=True
        )
        if claim.status == ClaimStatus.REVERSERT.value:
            raise ApprovalConflictError(
                "en reversert reiseregning eller kjørebok kan ikke sendes til attestering"
            )
        if not claim.items or claim.total_amount <= ZERO:
            raise ApprovalConflictError("kravet må ha minst en linje med positivt beløp")
        amount = claim.total_amount

    effective = await evaluate_effective_rules(
        db,
        company,
        document_kind=document_kind,
        amount=amount,
        party_id=party_id,
        dimension_value_ids=dim_ids,
    )
    active_member_roles = await _active_member_roles(db, company)

    existing = await db.scalar(
        select(AttesteringRequest)
        .options(selectinload(AttesteringRequest.steps))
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
            bank_drifted = (
                document_kind is DocumentKind.LEVERANDORFAKTURA
                and snapshot_bank_account is not None
                and approved_acct != snapshot_bank_account
            )
            amount_drifted = document_kind is DocumentKind.REISE and existing.amount != amount
            existing_actors = [
                step.actor_user_id
                for step in existing.steps
                if step.action == StepAction.GODKJENT.value and step.actor_user_id is not None
            ]
            rules_tightened = effective is not None and not steps_satisfy_rules(
                effective.matching_rules, existing_actors, active_member_roles
            )
            if not (bank_drifted or amount_drifted or rules_tightened):
                raise ApprovalConflictError("dokumentet er allerede attestert og godkjent")
        else:
            raise ApprovalConflictError(
                "det finnes allerede en aktiv attesteringsforespørsel for dette dokumentet"
            )

    matched = effective.primary_rule if effective is not None else None
    required_approvals = (
        required_approvals_for_rules(effective.matching_rules, active_member_roles)
        if effective is not None
        else 1
    )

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

    if request_id < 1 or request_id > _MAX_PG_INT32:
        raise ApprovalRequestNotFoundError("finner ikke attesteringsforespørselen")

    # Lock the target document BEFORE AttesteringRequest (matching
    # submit_for_approval / reise / leverandor lock order) and reload with
    # populate_existing=True so concurrent claim/invoice mutations cannot slip
    # past bank-account, amount, or reversal guards.
    target_ref = (
        await db.execute(
            select(AttesteringRequest.document_kind, AttesteringRequest.document_id).where(
                AttesteringRequest.id == request_id,
                AttesteringRequest.company_id == company.id,
            )
        )
    ).first()
    if target_ref is None:
        raise ApprovalRequestNotFoundError("finner ikke attesteringsforespørselen")
    target_kind, target_doc_id = str(target_ref[0]), int(target_ref[1])

    locked_invoice: SupplierInvoice | None = None
    locked_claim: TravelClaim | None = None
    if target_kind == DocumentKind.LEVERANDORFAKTURA.value:
        locked_inv_id = await db.scalar(
            select(SupplierInvoice.id)
            .where(
                SupplierInvoice.id == target_doc_id,
                SupplierInvoice.company_id == company.id,
            )
            .with_for_update()
        )
        if locked_inv_id is not None:
            locked_invoice = await leverandor_service.get_supplier_invoice(
                db,
                company=company,
                supplier_invoice_id=target_doc_id,
                populate_existing=True,
            )
    elif target_kind == DocumentKind.REISE.value:
        locked_claim_id = await db.scalar(
            select(TravelClaim.id)
            .where(
                TravelClaim.id == target_doc_id,
                TravelClaim.company_id == company.id,
            )
            .with_for_update()
        )
        if locked_claim_id is not None:
            locked_claim = await db.scalar(
                select(TravelClaim)
                .where(
                    TravelClaim.id == target_doc_id,
                    TravelClaim.company_id == company.id,
                )
                .execution_options(populate_existing=True)
            )

    req = await get_request_row(db, company=company, request_id=request_id, for_update=True)

    if req.status not in OPEN_REQUEST_STATUSES:
        raise ApprovalConflictError("attesteringsforespørselen er allerede ferdigbehandlet")

    eval_amount = req.amount
    eval_party_id: int | None = None
    eval_dim_ids: list[int] = []
    if req.document_kind == DocumentKind.REISE.value:
        if locked_claim is None:
            raise ApprovalConflictError("reiseregningen eller kjøreboken finnes ikke lenger")
        if locked_claim.status == ClaimStatus.REVERSERT.value:
            raise ApprovalConflictError(
                "en reversert reiseregning eller kjørebok kan ikke godkjennes"
            )
        if locked_claim.total_amount != req.amount:
            raise ApprovalConflictError(
                "beløpet på reiseregningen har endret seg etter innsending til "
                "attestering. Trekk tilbake og send inn kravet på nytt"
            )
        eval_amount = locked_claim.total_amount
    elif req.document_kind == DocumentKind.LEVERANDORFAKTURA.value:
        if locked_invoice is None:
            raise ApprovalConflictError("leverandørfakturaen finnes ikke lenger")
        settlement = await leverandor_service.settlement_of(
            db, company=company, invoice=locked_invoice
        )
        if settlement.payment_state is SupplierPaymentState.REVERSERT:
            raise ApprovalConflictError("en reversert leverandørfaktura kan ikke godkjennes")
        snap_acct = normalize_approval_bank_account(req.approved_bank_account)
        curr_acct = normalize_approval_bank_account(locked_invoice.supplier_bank_account)
        if snap_acct != curr_acct:
            raise ApprovalConflictError(
                "kontonummeret på leverandørfakturaen har endret seg etter innsending "
                "til attestering. Trekk tilbake og send inn fakturaen på nytt"
            )
        eval_amount = leverandor_service.effective_nok_gross(locked_invoice)
        if eval_amount != req.amount:
            raise ApprovalConflictError(
                "beløpet på leverandørfakturaen har endret seg etter innsending til "
                "attestering. Trekk tilbake og send inn fakturaen på nytt"
            )
        eval_party_id = locked_invoice.party_id
        eval_dim_ids = sorted(
            {
                dim_id
                for line in leverandor_service.lines_of(locked_invoice)
                for dim_id in line.dimension_value_ids
            }
        )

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

    approved_actors = {
        step.actor_user_id
        for step in req.steps
        if step.action == StepAction.GODKJENT.value and step.actor_user_id is not None
    }
    if user.id in approved_actors:
        raise AlreadyApprovedByUserError(
            "du har allerede godkjent trinn 1. Ved to-trinns attestering må en annen godkjenner "
            "utføre trinn 2"
        )

    active_member_roles = await _active_member_roles(db, company)
    effective_rules = await evaluate_effective_rules(
        db,
        company,
        document_kind=DocumentKind(req.document_kind),
        amount=eval_amount,
        party_id=eval_party_id,
        dimension_value_ids=eval_dim_ids,
    )
    policy_rules = effective_rules_list(effective_rules, req.matched_rule)
    effective_required_approvals = required_approvals_for_rules(
        policy_rules,
        active_member_roles,
        min_approvals=req.required_approvals,
    )

    eligible, refusal = _eligibility_for_rule(
        req,
        user_id=user.id,
        role=effective_role,
        active_member_roles=active_member_roles,
        effective_rules=effective_rules,
    )
    if not eligible:
        raise ApprovalForbiddenError(refusal or "du har ikke tilgang til å godkjenne dette kravet")

    # Segregation of Duties (SEC-14): forbid self-approval whenever enough
    # independent eligible approvers exist in the company to satisfy the remaining
    # approval steps (solo-owner / two-admin 2-step companies are not deadlocked).
    # Distinguish document originators (creator / claimant) from the submitter so
    # an originator cannot self-approve simply because another admin submitted the
    # document to the approval queue, while a non-originator submitter is not
    # deadlocked by an originator who is barred from self-approving.
    doc_originators: set[int] = set()
    req_originators: set[int] = set()
    if req.requested_by_user_id is not None:
        req_originators.add(req.requested_by_user_id)
    if req.document_kind == DocumentKind.LEVERANDORFAKTURA.value:
        if locked_invoice is not None and locked_invoice.created_by_user_id is not None:
            doc_originators.add(locked_invoice.created_by_user_id)
    elif req.document_kind == DocumentKind.REISE.value and locked_claim is not None:
        if locked_claim.created_by_user_id is not None:
            doc_originators.add(locked_claim.created_by_user_id)
        if locked_claim.employee_id is not None:
            from myntos.domain.lonn.models import Employee

            emp_uid = await db.scalar(
                select(Employee.user_id).where(
                    Employee.id == locked_claim.employee_id,
                    Employee.company_id == company.id,
                )
            )
            if emp_uid is not None:
                doc_originators.add(emp_uid)

    if user.id in doc_originators or user.id in req_originators:
        excluded_alternatives = (
            doc_originators if user.id in doc_originators else (doc_originators | req_originators)
        )
        other_eligible_count = sum(
            1
            for uid, m_role in active_member_roles.items()
            if uid != user.id
            and uid not in approved_actors
            and uid not in excluded_alternatives
            and _eligibility_for_rule(
                req,
                user_id=uid,
                role=m_role,
                active_member_roles=active_member_roles,
                effective_rules=effective_rules,
            )[0]
        )
        remaining_steps = max(1, effective_required_approvals - len(approved_actors))
        if other_eligible_count >= remaining_steps:
            raise ApprovalForbiddenError(
                "du kan ikke godkjenne din egen forespørsel eller eget utlegg når selskapet har "
                "en annen godkjenner"
            )

    if effective_required_approvals > req.required_approvals:
        req.required_approvals = effective_required_approvals

    next_step = req.approvals_count + 1
    post_step_actors = approved_actors | {user.id}
    if next_step >= req.required_approvals and not steps_satisfy_rules(
        policy_rules,
        post_step_actors,
        active_member_roles,
        min_approvals=req.required_approvals,
    ):
        raise ApprovalConflictError(
            "attesteringsreglene har blitt strengere etter innsending. Trekk tilbake og send "
            "inn dokumentet på nytt"
        )

    now = utc_now()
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
        if (
            req.document_kind == DocumentKind.REISE.value
            and locked_claim is not None
            and locked_claim.status == ClaimStatus.UTKAST.value
        ):
            await reise_service.approve_claim(
                db,
                company=company,
                claim_id=locked_claim.id,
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

    active_member_roles = await _active_member_roles(db, company)
    _, target_eval_meta = await _load_targets(db, company, [req])
    eval_meta = target_eval_meta.get((req.document_kind, req.document_id))
    eval_amount = eval_meta[0] if eval_meta is not None else req.amount
    eval_party_id = eval_meta[1] if eval_meta is not None else None
    eval_dim_ids = eval_meta[2] if eval_meta is not None else ()
    effective_rules = await evaluate_effective_rules(
        db,
        company,
        document_kind=DocumentKind(req.document_kind),
        amount=eval_amount,
        party_id=eval_party_id,
        dimension_value_ids=eval_dim_ids,
    )
    eligible, refusal = _eligibility_for_rule(
        req,
        user_id=user.id,
        role=effective_role,
        active_member_roles=active_member_roles,
        effective_rules=effective_rules,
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
        evaluate_effective_rules_fn=evaluate_effective_rules,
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
    await _assert_travel_claim_approved_impl(
        db,
        company,
        claim,
        evaluate_rules_fn=evaluate_rules,
        evaluate_effective_rules_fn=evaluate_effective_rules,
    )

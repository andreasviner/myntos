"""Event-driven push notification payloads, triggers, and background scheduling."""

from __future__ import annotations

import asyncio
from datetime import date
from typing import TYPE_CHECKING, cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

if TYPE_CHECKING:
    from fastapi import BackgroundTasks, Request

from myntos.core.config import Settings
from myntos.core.i18n import normalize_language
from myntos.domain.attestering.models import (
    AttesteringRequest,
    AttesteringRule,
)
from myntos.domain.identity.access import Permission
from myntos.domain.identity.models import CompanyMembership
from myntos.domain.ledger.models import Company
from myntos.domain.notifications.models import (
    DEFAULT_SUPPLIER_DUE_HOURS_CSV,
    DEFAULT_UNPAID_INVOICE_STAGES_CSV,
    DeliveryStatus,
    NotificationCategory,
    PushDevice,
)
from myntos.domain.notifications.transport import PushPayload, brand_display_name

from ._common import (
    _PENDING_PUSH_TASKS,
    _pkg_attr,
    logger,
    parse_supplier_due_hours,
    parse_unpaid_invoice_stages,
)
from .dispatch import _eligible_company_recipients, dispatch_to_recipient, snapshot_devices


async def _user_has_active_device(db: AsyncSession, user_id: int) -> bool:
    row = await db.scalar(
        select(PushDevice.id)
        .where(PushDevice.user_id == user_id, PushDevice.is_active.is_(True))
        .limit(1)
    )
    return row is not None


async def _company_has_active_device(db: AsyncSession, company_id: int) -> bool:
    row = await db.scalar(
        select(PushDevice.id)
        .join(CompanyMembership, CompanyMembership.user_id == PushDevice.user_id)
        .where(
            CompanyMembership.company_id == company_id,
            PushDevice.is_active.is_(True),
        )
        .limit(1)
    )
    return row is not None


def _resolve_sessions(request: Request) -> async_sessionmaker[AsyncSession]:
    from myntos.api.v1.saft_innlesing import get_import_sessions

    provider = request.app.dependency_overrides.get(get_import_sessions, get_import_sessions)
    return cast(async_sessionmaker[AsyncSession], provider())


async def schedule_incoming_invoice_push(
    db: AsyncSession,
    request: Request,
    background: BackgroundTasks,
    *,
    company_id: int,
    channel: str,
    document_id: int,
    is_credit_note: bool = False,
    count: int = 1,
) -> None:
    """Commit and queue an incoming-invoice push only if the company has an active device."""
    if not await _company_has_active_device(db, company_id):
        return
    await db.commit()
    background.add_task(
        _pkg_attr("notify_incoming_invoice_bg", notify_incoming_invoice_bg),
        _resolve_sessions(request),
        company_id=company_id,
        channel=channel,
        document_id=document_id,
        is_credit_note=is_credit_note,
        count=count,
    )


async def schedule_attestering_push(
    db: AsyncSession,
    request: Request,
    background: BackgroundTasks,
    *,
    company_id: int,
    request_id: int,
    exclude_user_id: int | None = None,
) -> None:
    """Commit and queue an attestering push only if the company has an active device."""
    if not await _company_has_active_device(db, company_id):
        return
    await db.commit()
    background.add_task(
        _pkg_attr("notify_attestering_bg", notify_attestering_bg),
        _resolve_sessions(request),
        company_id=company_id,
        request_id=request_id,
        exclude_user_id=exclude_user_id,
    )


async def schedule_agent_approval_push(
    db: AsyncSession,
    request: Request,
    background: BackgroundTasks,
    *,
    user_id: int,
    company_id: int,
    approval_id: int,
) -> None:
    """Commit and queue an agent-approval push only if the key owner has an active device."""
    if not await _user_has_active_device(db, user_id):
        return
    await db.commit()
    background.add_task(
        _pkg_attr("notify_agent_approval_bg", notify_agent_approval_bg),
        _resolve_sessions(request),
        user_id=user_id,
        company_id=company_id,
        approval_id=approval_id,
    )


async def dispatch_agent_approval_task(
    db: AsyncSession,
    request: Request,
    *,
    user_id: int,
    company_id: int,
    approval_id: int,
) -> None:
    """Spawn a fire-and-forget push task after ``hold_for_approval`` commits."""
    if not await _user_has_active_device(db, user_id):
        return
    bg_fn = _pkg_attr("notify_agent_approval_bg", notify_agent_approval_bg)
    task: asyncio.Task[object] = asyncio.create_task(
        bg_fn(
            _resolve_sessions(request),
            user_id=user_id,
            company_id=company_id,
            approval_id=approval_id,
        )
    )
    _PENDING_PUSH_TASKS.add(task)
    task.add_done_callback(_PENDING_PUSH_TASKS.discard)


def _incoming_invoice_payload(
    *,
    company_id: int,
    channel: str,
    document_id: int,
    is_credit_note: bool,
    count: int,
    language: str,
) -> PushPayload:
    lang = normalize_language(language)
    brand = brand_display_name()
    route = (
        f"/innkommende/ehf/{document_id}"
        if channel == "ehf"
        else f"/innkommende/epost/{document_id}"
        if count == 1
        else "/innkommende"
    )
    if lang == "en":
        if is_credit_note:
            title = "New credit note received"
            body = f"A new incoming credit note is waiting in Incoming. Open {brand} to review."
        elif count > 1:
            title = f"{count} new invoices received"
            body = f"New incoming attachments are waiting in Incoming. Open {brand} to review."
        else:
            title = "New invoice received"
            body = (
                f"A new incoming invoice is waiting in Incoming. Open {brand} to review and book."
            )
    elif is_credit_note:
        title = "Ny kreditnota mottatt"
        body = f"En ny innkommende kreditnota venter i Innkommende. Åpne {brand} for å se den."
    elif count > 1:
        title = f"{count} nye fakturaer mottatt"
        body = f"Nye vedlegg venter i Innkommende. Åpne {brand} for å gjennomgå og bokføre."
    else:
        title = "Ny faktura mottatt"
        body = f"En ny innkommende faktura venter i Innkommende. Åpne {brand} for å bokføre."

    return PushPayload(
        title=title,
        body=body,
        category=NotificationCategory.INCOMING_INVOICES.value,
        event_type=f"incoming_{channel}",
        channel_id="invoices",
        time_sensitive=False,
        data={
            "type": f"incoming_{channel}",
            "company_id": company_id,
            "route": route,
            "document_id": document_id,
        },
    )


async def notify_incoming_invoice(
    db: AsyncSession,
    *,
    company_id: int,
    channel: str,
    document_id: int,
    is_credit_note: bool = False,
    count: int = 1,
    settings: Settings | None = None,
) -> int:
    """Push-notify eligible members when an incoming EHF or e-mail invoice arrives."""
    recipients = await _eligible_company_recipients(
        db,
        company_id,
        category=NotificationCategory.INCOMING_INVOICES,
    )
    # Snapshot plain recipient fields before dispatch_to_recipient commits per
    # push and releases the DB session around HTTP I/O.
    work_items = [
        (
            rec.user.id,
            snapshot_devices(rec.devices),
            _incoming_invoice_payload(
                company_id=company_id,
                channel=channel,
                document_id=document_id,
                is_credit_note=is_credit_note,
                count=count,
                language=rec.user.preferred_language,
            ),
            f"user:{rec.user.id}:incoming:{company_id}:{channel}:{document_id}",
        )
        for rec in recipients
    ]
    dispatch_fn = _pkg_attr("dispatch_to_recipient", dispatch_to_recipient)
    sent = 0
    for uid, devices, payload, dedupe_key in work_items:
        status = await dispatch_fn(
            db,
            user_id=uid,
            company_id=company_id,
            devices=devices,
            payload=payload,
            category=NotificationCategory.INCOMING_INVOICES,
            dedupe_key=dedupe_key,
            settings=settings,
        )
        if status is DeliveryStatus.SENT:
            sent += 1
    return sent


async def notify_incoming_invoice_bg(
    sessions: async_sessionmaker[AsyncSession],
    *,
    company_id: int,
    channel: str,
    document_id: int,
    is_credit_note: bool = False,
    count: int = 1,
) -> None:
    """Fire-and-forget background wrapper for incoming invoice push notifications."""
    try:
        notify_fn = _pkg_attr("notify_incoming_invoice", notify_incoming_invoice)
        async with sessions() as db:
            await notify_fn(
                db,
                company_id=company_id,
                channel=channel,
                document_id=document_id,
                is_credit_note=is_credit_note,
                count=count,
            )
            await db.commit()
    except Exception as exc:
        logger.warning(
            "Incoming invoice push dispatch failed for company %d: %s",
            company_id,
            type(exc).__name__,
        )


def _attestering_payload(*, company_id: int, request_id: int, language: str) -> PushPayload:
    lang = normalize_language(language)
    brand = brand_display_name()
    if lang == "en":
        title = "Approval required"
        body = f"A new bill or expense claim is waiting for your approval in {brand}."
    else:
        title = "Venter på attestering"
        body = f"Et nytt bilag eller utlegg venter på din attestering i {brand}."
    return PushPayload(
        title=title,
        body=body,
        category=NotificationCategory.APPROVALS.value,
        event_type="attestering_request",
        channel_id="approvals",
        time_sensitive=False,
        data={
            "type": "attestering_request",
            "company_id": company_id,
            "route": "/alerts",
            "request_id": request_id,
        },
    )


async def notify_attestering_request(
    db: AsyncSession,
    *,
    company_id: int,
    request_id: int,
    exclude_user_id: int | None = None,
    settings: Settings | None = None,
) -> int:
    """Notify eligible approvers when a supplier invoice or travel claim awaits approval."""
    from myntos.domain.attestering.models import AttesteringStep, DocumentKind, StepAction
    from myntos.domain.attestering.service._hydration import _load_targets
    from myntos.domain.attestering.service.eligibility import (
        actor_eligible_for_rules,
        effective_rules_list,
    )
    from myntos.domain.attestering.service.rules import (
        _active_member_roles,
        evaluate_effective_rules,
    )
    from myntos.domain.attestering.service.types import OPEN_REQUEST_STATUSES

    req = await db.scalar(
        select(AttesteringRequest).where(
            AttesteringRequest.id == request_id,
            AttesteringRequest.company_id == company_id,
        )
    )
    if req is None or req.status not in OPEN_REQUEST_STATUSES:
        return 0

    rule: AttesteringRule | None = None
    if req.matched_rule_id is not None:
        rule = await db.scalar(
            select(AttesteringRule).where(
                AttesteringRule.id == req.matched_rule_id,
                AttesteringRule.company_id == company_id,
            )
        )

    company = await db.scalar(
        select(Company).where(Company.id == company_id, Company.closed_at.is_(None))
    )
    if company is None:
        return 0

    targets, target_eval_meta = await _load_targets(db, company, [req])
    target = targets.get((req.document_kind, req.document_id))
    if target is not None and target.document_status == "reversert":
        return 0

    eval_meta = target_eval_meta.get((req.document_kind, req.document_id))
    eval_amount = eval_meta[0] if eval_meta is not None else req.amount
    eval_party_id = eval_meta[1] if eval_meta is not None else None
    eval_dim_ids = eval_meta[2] if eval_meta is not None else ()

    approved_actors = {
        int(uid)
        for uid in await db.scalars(
            select(AttesteringStep.actor_user_id).where(
                AttesteringStep.request_id == req.id,
                AttesteringStep.company_id == company_id,
                AttesteringStep.action == StepAction.GODKJENT.value,
                AttesteringStep.actor_user_id.is_not(None),
            )
        )
        if uid is not None
    }
    active_member_roles = await _active_member_roles(db, company)
    # Re-evaluate all active matching rules on the target document (mirroring
    # approve_request and _hydrate_requests) so multi-rule unions, supplier or
    # dimension-scoped rules, and tightened post-submission rules produce the
    # exact same recipient set as approve_request.
    effective_rules = await evaluate_effective_rules(
        db,
        company,
        document_kind=DocumentKind(req.document_kind),
        amount=eval_amount,
        party_id=eval_party_id,
        dimension_value_ids=eval_dim_ids,
    )
    policy_rules = effective_rules_list(effective_rules, rule)
    eligible_user_ids = {
        uid
        for uid, m_role in active_member_roles.items()
        if uid != exclude_user_id
        and uid not in approved_actors
        and actor_eligible_for_rules(
            policy_rules,
            user_id=uid,
            role=m_role,
            approved_actors=approved_actors,
            active_member_roles=active_member_roles,
            min_required_approvals=req.required_approvals,
        )[0]
    }
    if not eligible_user_ids:
        return 0

    # Filter strictly by the exact attestering eligibility set (mirroring
    # _role_satisfies + _eligibility_for_rule) without collapsing roles into
    # coarse permissions or intersecting designated approvers with org:manage.
    recipients = await _eligible_company_recipients(
        db,
        company_id,
        category=NotificationCategory.APPROVALS,
        required_permission=Permission.LEDGER_WRITE,
        exclude_user_id=exclude_user_id,
        only_user_ids=eligible_user_ids,
    )
    work_items = [
        (
            rec.user.id,
            snapshot_devices(rec.devices),
            _attestering_payload(
                company_id=company_id,
                request_id=request_id,
                language=rec.user.preferred_language,
            ),
            f"user:{rec.user.id}:attestering:{company_id}:{request_id}",
        )
        for rec in recipients
    ]
    dispatch_fn = _pkg_attr("dispatch_to_recipient", dispatch_to_recipient)
    sent = 0
    for uid, devices, payload, dedupe_key in work_items:
        status = await dispatch_fn(
            db,
            user_id=uid,
            company_id=company_id,
            devices=devices,
            payload=payload,
            category=NotificationCategory.APPROVALS,
            dedupe_key=dedupe_key,
            settings=settings,
        )
        if status is DeliveryStatus.SENT:
            sent += 1
    return sent


async def notify_attestering_bg(
    sessions: async_sessionmaker[AsyncSession],
    *,
    company_id: int,
    request_id: int,
    exclude_user_id: int | None = None,
) -> None:
    """Background wrapper for attestering approval push notifications."""
    try:
        notify_fn = _pkg_attr("notify_attestering_request", notify_attestering_request)
        async with sessions() as db:
            await notify_fn(
                db,
                company_id=company_id,
                request_id=request_id,
                exclude_user_id=exclude_user_id,
            )
            await db.commit()
    except Exception as exc:
        logger.warning(
            "Attestering push dispatch failed for company %d: %s",
            company_id,
            type(exc).__name__,
        )


def _agent_approval_payload(
    *,
    company_id: int,
    approval_id: int,
    language: str,
    allow_time_sensitive: bool,
) -> PushPayload:
    lang = normalize_language(language)
    brand = brand_display_name()
    if lang == "en":
        title = "Approval requested"
        body = f"An AI agent or integration is waiting for your approval in {brand}."
    else:
        title = "Godkjenning venter"
        body = f"En KI-agent eller integrasjon venter på din godkjenning i {brand}."
    return PushPayload(
        title=title,
        body=body,
        category=NotificationCategory.APPROVALS.value,
        event_type="agent_approval",
        channel_id="approvals",
        time_sensitive=allow_time_sensitive,
        data={
            "type": "agent_approval",
            "company_id": company_id,
            "route": "/alerts",
            "approval_id": approval_id,
        },
    )


async def notify_agent_approval(
    db: AsyncSession,
    *,
    user_id: int,
    company_id: int,
    approval_id: int,
    settings: Settings | None = None,
) -> int:
    """Notify the owner of an AI agent key when a held action needs human sign-off."""
    recipients = await _eligible_company_recipients(
        db,
        company_id,
        category=NotificationCategory.APPROVALS,
        only_user_ids={user_id},
    )
    work_items = [
        (
            rec.user.id,
            snapshot_devices(rec.devices),
            _agent_approval_payload(
                company_id=company_id,
                approval_id=approval_id,
                language=rec.user.preferred_language,
                allow_time_sensitive=rec.allow_time_sensitive,
            ),
            f"user:{rec.user.id}:agent_approval:{company_id}:{approval_id}",
        )
        for rec in recipients
    ]
    dispatch_fn = _pkg_attr("dispatch_to_recipient", dispatch_to_recipient)
    sent = 0
    for uid, devices, payload, dedupe_key in work_items:
        status = await dispatch_fn(
            db,
            user_id=uid,
            company_id=company_id,
            devices=devices,
            payload=payload,
            category=NotificationCategory.APPROVALS,
            dedupe_key=dedupe_key,
            settings=settings,
        )
        if status is DeliveryStatus.SENT:
            sent += 1
    return sent


async def notify_agent_approval_bg(
    sessions: async_sessionmaker[AsyncSession],
    *,
    user_id: int,
    company_id: int,
    approval_id: int,
) -> None:
    """Background wrapper for AI agent approval push notifications."""
    try:
        notify_fn = _pkg_attr("notify_agent_approval", notify_agent_approval)
        async with sessions() as db:
            await notify_fn(
                db,
                user_id=user_id,
                company_id=company_id,
                approval_id=approval_id,
            )
            await db.commit()
    except Exception as exc:
        logger.warning(
            "Agent approval push dispatch failed for company %d: %s",
            company_id,
            type(exc).__name__,
        )


def _unpaid_invoice_payload(
    *,
    company_id: int,
    sales_document_id: int,
    days_overdue: int,
    language: str,
    allow_time_sensitive: bool,
) -> PushPayload:
    lang = normalize_language(language)
    brand = brand_display_name()
    is_urgent = days_overdue >= 14 and allow_time_sensitive
    if lang == "en":
        title = "Unpaid invoice past due"
        body = (
            f"An issued sales invoice is still unpaid {days_overdue} days after due date. "
            f"Open {brand} to follow up or send a reminder."
        )
    else:
        title = "Ubetalt faktura over forfall"
        body = (
            f"En utgående faktura er fortsatt ubetalt {days_overdue} dager etter forfall. "
            f"Åpne {brand} for å følge opp eller sende purring."
        )
    return PushPayload(
        title=title,
        body=body,
        category=NotificationCategory.UNPAID_INVOICES.value,
        event_type="unpaid_invoice",
        channel_id="invoices",
        time_sensitive=is_urgent,
        data={
            "type": "unpaid_invoice",
            "company_id": company_id,
            "route": f"/faktura/{sales_document_id}",
            "document_id": sales_document_id,
        },
    )


async def notify_unpaid_invoice(
    db: AsyncSession,
    *,
    company_id: int,
    sales_document_id: int,
    days_overdue: int,
    stage: str,
    settings: Settings | None = None,
) -> int:
    """Push-notify eligible members when PSD2 sync confirms an overdue invoice is unpaid."""
    recipients = await _eligible_company_recipients(
        db,
        company_id,
        category=NotificationCategory.UNPAID_INVOICES,
    )
    work_items = [
        (
            rec.user.id,
            snapshot_devices(rec.devices),
            _unpaid_invoice_payload(
                company_id=company_id,
                sales_document_id=sales_document_id,
                days_overdue=days_overdue,
                language=rec.user.preferred_language,
                allow_time_sensitive=rec.allow_time_sensitive,
            ),
            f"user:{rec.user.id}:unpaid:{company_id}:{sales_document_id}:{stage}",
        )
        for rec in recipients
        if stage
        in parse_unpaid_invoice_stages(
            DEFAULT_UNPAID_INVOICE_STAGES_CSV
            if rec.prefs is None
            else rec.prefs.unpaid_invoice_stages
        )
    ]
    dispatch_fn = _pkg_attr("dispatch_to_recipient", dispatch_to_recipient)
    sent = 0
    for uid, devices, payload, dedupe_key in work_items:
        status = await dispatch_fn(
            db,
            user_id=uid,
            company_id=company_id,
            devices=devices,
            payload=payload,
            category=NotificationCategory.UNPAID_INVOICES,
            dedupe_key=dedupe_key,
            settings=settings,
        )
        if status is DeliveryStatus.SENT:
            sent += 1
    return sent


def _unplanned_bill_payload(
    *,
    company_id: int,
    source: str,
    bill_id: int,
    due_date: date,
    hours_before: int,
    route: str,
    language: str,
    allow_time_sensitive: bool,
) -> PushPayload:
    lang = normalize_language(language)
    brand = brand_display_name()
    due_nb = due_date.strftime("%d.%m.%Y")
    due_en = due_date.isoformat()
    is_urgent = hours_before in {6, 0} and allow_time_sensitive
    channel_id = "urgent_deadlines" if hours_before in {6, 0} else "invoices"

    if lang == "en":
        if hours_before == 48:
            title = "Invoice due in 48 hours"
            body = (
                f"No payment is scheduled for an incoming invoice due {due_en}. "
                f"Open {brand} to schedule payment."
            )
        elif hours_before == 24:
            title = "Invoice due tomorrow"
            body = (
                f"No payment is scheduled for an incoming invoice due {due_en}. "
                f"Open {brand} to review and pay."
            )
        elif hours_before == 6:
            title = "Invoice due in 6 hours"
            body = (
                f"Urgent: no payment is scheduled for an invoice due today ({due_en}). "
                f"Open {brand} to pay before bank cutoff."
            )
        else:
            title = "Invoice due now"
            body = (
                f"Urgent: payment deadline reached today ({due_en}) with no payment scheduled. "
                f"Open {brand} immediately."
            )
    elif hours_before == 48:
        title = "Faktura forfaller om 48 timer"
        body = (
            f"Ingen betaling er planlagt for en innkommende faktura med forfall {due_nb}. "
            f"Åpne {brand} for å planlegge betaling."
        )
    elif hours_before == 24:
        title = "Faktura forfaller i morgen"
        body = (
            f"Ingen betaling er planlagt for en innkommende faktura med forfall {due_nb}. "
            f"Åpne {brand} for å se og betale."
        )
    elif hours_before == 6:
        title = "6 timer til betalingsfrist"
        body = (
            f"Haster: ingen betaling er planlagt for en faktura som forfaller i dag ({due_nb}). "
            f"Åpne {brand} før bankens frist."
        )
    else:
        title = "Faktura forfaller nå"
        body = (
            f"Haster: forfallsdato ({due_nb}) er nådd uten planlagt betaling. "
            f"Åpne {brand} for å betale."
        )

    return PushPayload(
        title=title,
        body=body,
        category=NotificationCategory.SUPPLIER_DUE.value,
        event_type=f"supplier_due_{hours_before}h",
        channel_id=channel_id,
        time_sensitive=is_urgent,
        data={
            "type": f"supplier_due_{hours_before}h",
            "company_id": company_id,
            "route": route,
            "source": source,
            "bill_id": bill_id,
        },
    )


async def notify_unplanned_bill_due(
    db: AsyncSession,
    *,
    company_id: int,
    source: str,
    bill_id: int,
    due_date: date,
    hours_before: int,
    route: str,
    settings: Settings | None = None,
) -> int:
    """Push-notify eligible members when an incoming/supplier bill nears due without payment."""
    recipients = await _eligible_company_recipients(
        db,
        company_id,
        category=NotificationCategory.SUPPLIER_DUE,
    )
    work_items = [
        (
            rec.user.id,
            snapshot_devices(rec.devices),
            _unplanned_bill_payload(
                company_id=company_id,
                source=source,
                bill_id=bill_id,
                due_date=due_date,
                hours_before=hours_before,
                route=route,
                language=rec.user.preferred_language,
                allow_time_sensitive=rec.allow_time_sensitive,
            ),
            f"user:{rec.user.id}:bill_due:{company_id}:{source}:{bill_id}:{hours_before}h",
        )
        for rec in recipients
        if hours_before
        in parse_supplier_due_hours(
            DEFAULT_SUPPLIER_DUE_HOURS_CSV if rec.prefs is None else rec.prefs.supplier_due_hours
        )
    ]
    dispatch_fn = _pkg_attr("dispatch_to_recipient", dispatch_to_recipient)
    sent = 0
    for uid, devices, payload, dedupe_key in work_items:
        status = await dispatch_fn(
            db,
            user_id=uid,
            company_id=company_id,
            devices=devices,
            payload=payload,
            category=NotificationCategory.SUPPLIER_DUE,
            dedupe_key=dedupe_key,
            settings=settings,
        )
        if status is DeliveryStatus.SENT:
            sent += 1
    return sent

"""Response rendering helpers for :mod:`myntos.api.v1.approvals`."""

from __future__ import annotations

import json
from typing import Any

from myntos.api.deps import (
    KEY_ALWAYS_APPROVE_EXTENSION,
    KEY_ID_PORTEN_EXTENSION,
    KEY_ID_PORTEN_PURPOSE_EXTENSION,
    KEY_MOTTAK_MAIL_EXTENSION,
    KEY_PSD2_EXTENSION,
    KEY_SEND_EXTENSION,
    CompanyContext,
    DbSession,
)
from myntos.api.v1.approvals_schemas import (
    ApprovalFileResponse,
    ApprovalResponse,
    FilingRequest,
)
from myntos.auth import approval_fingerprints, approval_targets, approvals
from myntos.auth.idporten.client import IDPORTEN_PURPOSES, IdPortenPurpose
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.domain.identity.models import AgentApproval, AgentApprovalKind, FilingType


def body_of(approval: AgentApproval) -> Any | None:
    if approval.body is None:
        return None
    if "json" in (approval.content_type or "").lower():
        try:
            return json.loads(approval.body)
        except ValueError:
            pass
    # Never leave a non-empty held body invisible on /godkjenning/.
    preview = approval.body[:2048].decode("utf-8", errors="replace")
    return {"_raw_body": preview}


def declared_operation(app: Any, approval: AgentApproval) -> dict[str, Any]:
    """What the route a request goes to says about itself; nothing for a request to file."""
    if approval.kind is AgentApprovalKind.FILING:
        return {}
    return approvals.operation_for(app, approval.method, approval.path) or {}


def id_porten_purpose(declared: dict[str, Any]) -> IdPortenPurpose | None:
    raw = declared.get(KEY_ID_PORTEN_PURPOSE_EXTENSION)
    if isinstance(raw, str) and raw in IDPORTEN_PURPOSES:
        return raw
    return None


def build_response(
    approval: AgentApproval,
    *,
    user_id: int | None,
    app: Any,
    target: list[str] | None = None,
) -> ApprovalResponse:
    stored: dict[str, Any] = json.loads(approval.result) if approval.result else {}
    declared = declared_operation(app, approval)
    base = get_settings().frontend_base_url.rstrip("/")
    filing = None
    if approval.kind is AgentApprovalKind.FILING and approval.filing_type is not None:
        filing = FilingRequest(
            type=FilingType(approval.filing_type),
            aar=approval.filing_year or 0,
            termin=approval.filing_period,
            naering=approval.filing_category,
        )
    return ApprovalResponse(
        id=approval.id,
        company_id=approval.company_id,
        kind=approval.kind.value,
        status=approvals.status_of(approval, now=utc_now()),
        scope=approval.scope,
        label=approval.label,
        sends_out=declared.get(KEY_SEND_EXTENSION) is True,
        always_approve=declared.get(KEY_ALWAYS_APPROVE_EXTENSION) is True,
        needs_id_porten=declared.get(KEY_ID_PORTEN_EXTENSION) is True,
        id_porten_purpose=id_porten_purpose(declared),
        is_psd2=bool(approval.is_psd2 or declared.get(KEY_PSD2_EXTENSION) is True),
        key_psd2_read_allowed=bool(approval.key.psd2_read_allowed),
        is_mottak_mail=bool(
            approval.is_mottak_mail or declared.get(KEY_MOTTAK_MAIL_EXTENSION) is True
        ),
        key_mottak_mail_read_allowed=bool(approval.key.mottak_mail_read_allowed),
        note=approval.note,
        target=target or [],
        method=approval.method,
        path=approval.path,
        query=approval.query,
        body=body_of(approval),
        form=json.loads(approval.form) if approval.form else None,
        files=[
            ApprovalFileResponse(
                id=item.id,
                filename=item.filename,
                content_type=item.content_type,
                size=item.size,
                attach=item.attach,
                available=item.content is not None,
            )
            for item in approval.files
        ],
        filing=filing,
        key_id=approval.key_id,
        key_name=approval.key.name,
        person_name=approval.key.user.full_name,
        is_own=user_id is not None and approval.key.user_id == user_id,
        created_at=as_utc(approval.created_at),
        expires_at=as_utc(approval.expires_at),
        decided_at=None if approval.decided_at is None else as_utc(approval.decided_at),
        decision_note=approval.decision_note,
        result_status=approval.result_status,
        result=stored.get("body", stored.get("filing_id")),
        attachments=stored.get("attachments", []),
        url=f"{base}/godkjenning/#godkjenning-{approval.id}",
    )


async def build_shown_response(
    db: DbSession,
    app: Any,
    context: CompanyContext,
    approval: AgentApproval,
    *,
    user_id: int | None,
) -> ApprovalResponse:
    """:func:`build_response`, with waiting target descriptions scoped to caller's role & user."""
    target: list[str] = []
    if (
        approval.kind is AgentApprovalKind.REQUEST
        and approvals.status_of(approval, now=utc_now()) == "pending"
    ):
        target = await approval_targets.describe(
            db,
            app,
            context.company,
            approval.method,
            approval.path,
            role=context.membership.role,
            user_id=context.membership.user_id,
            body=approval.body,
        )
        if approval.target_fingerprint is not None:
            current_fp = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                context.company,
                approval.method,
                approval.path,
                body=approval.body,
            )
            if current_fp != approval.target_fingerprint:
                target.append(
                    "Advarsel: Grunnlaget er endret etter at forespørselen ble opprettet "
                    "og kan ikke godkjennes."
                )
    return build_response(approval, user_id=user_id, app=app, target=target)

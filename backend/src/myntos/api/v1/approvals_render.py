"""Response rendering helpers for :mod:`myntos.api.v1.approvals`."""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import UploadFile, status
from sqlalchemy import or_, select, update
from sqlalchemy.orm import selectinload

from myntos.api.deps import (
    KEY_ALWAYS_APPROVE_EXTENSION,
    KEY_ID_PORTEN_EXTENSION,
    KEY_ID_PORTEN_PURPOSE_EXTENSION,
    KEY_MOTTAK_MAIL_EXTENSION,
    KEY_PSD2_EXTENSION,
    KEY_SCOPE_EXTENSION,
    KEY_SEND_EXTENSION,
    CompanyContext,
    DbSession,
)
from myntos.api.psd2_gate import company_has_psd2_statements
from myntos.api.v1.approvals_schemas import (
    ApprovalFileResponse,
    ApprovalResponse,
    ApproveRequest,
    FilingRequest,
)
from myntos.auth import agent_keys, approval_fingerprints, approval_targets, approvals
from myntos.auth.idporten.client import IDPORTEN_PURPOSES, IdPortenPurpose
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.core.error_messages_en import localize_text
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.errors import DocumentTooLargeError
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.identity.errors import (
    ApprovalNotPendingError,
    ApprovalTooLargeError,
    InvalidAgentScopeError,
    MissingScopeError,
    NotForAgentKeysError,
    PermissionDeniedError,
)
from myntos.domain.identity.models import (
    AgentApproval,
    AgentApprovalFile,
    AgentApprovalKind,
    AgentApprovalStatus,
    AgentKey,
    AgentKeyScope,
    CompanyMembership,
    FilingType,
    OrganizationRole,
)

logger = logging.getLogger(__name__)


def body_of(approval: AgentApproval) -> Any | None:
    if approval.body is None:
        return None
    if approvals.is_json_content_type(approval.content_type):
        try:
            return json.loads(approval.body)
        except (ValueError, UnicodeDecodeError, RecursionError):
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


def _approval_company_subpath(company_id: int, raw_path: str) -> str | None:
    """Extract normalized subpath under ``/api/v1/companies/{company_id}``, failing closed."""
    if "//" in raw_path:
        return None
    normalized = raw_path.rstrip("/")
    segments = normalized.split("/")
    if "." in segments or ".." in segments:
        return None
    prefix = f"/api/v1/companies/{company_id}"
    if normalized == prefix:
        return ""
    if normalized.startswith(prefix + "/"):
        return normalized[len(prefix) :]
    return None


def _body_has_extra_mail_ids(body: bytes | None) -> bool:
    """Return True (failing closed on malformed JSON) when body references ``extra_mail_ids``."""
    if not body:
        return False
    try:
        parsed = json.loads(body)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return True
    if not isinstance(parsed, dict):
        return True
    extra = parsed.get("extra_mail_ids")
    return not (extra is None or (isinstance(extra, list) and len(extra) == 0))


async def _agent_key_may_see_target(
    db: DbSession,
    app: Any,
    context: CompanyContext,
    approval: AgentApproval,
) -> bool:
    """Block unapproved agent keys from reading PSD2 or Mottatt-email details via ``target``.

    Human reviewers on ``/godkjenning/`` always see full ``target`` descriptions
    and drift warnings. External agent keys polling ``GET /godkjenninger`` must
    not be able to queue a held PSD2 or Mottatt-email request and immediately
    exfiltrate bank accounts, transaction counterparties, email subjects, or
    sender addresses from ``target`` (or use drift warnings as a mutation
    oracle) while ``psd2_read_allowed`` / ``mottak_mail_read_allowed`` is False.
    """
    key = context.agent_key
    if key is None:
        return True
    declared = declared_operation(app, approval)
    subpath = _approval_company_subpath(context.company.id, approval.path)
    if not key.psd2_read_allowed:
        if (
            approval.is_psd2
            or declared.get(KEY_PSD2_EXTENSION) is True
            or subpath is None
            or subpath.startswith("/betalinger/bankkobling")
        ):
            return False
        if subpath.startswith(
            ("/bank/", "/betalinger/splitt-bilag", "/likviditet")
        ) and await company_has_psd2_statements(db, context.company.id):
            return False
    mottak_sensitive = (
        approval.is_mottak_mail
        or declared.get(KEY_MOTTAK_MAIL_EXTENSION) is True
        or subpath is None
        or subpath.startswith(
            (
                "/mottak/epost",
                "/mottak/koble-bilag",
                "/mottak/godkjente-avsendere",
                "/autopost/kjor",
            )
        )
        or (subpath.startswith("/bank/linjer/") and "/mottak/" in subpath)
        or (subpath.startswith("/peppol/innkommende/") and _body_has_extra_mail_ids(approval.body))
    )
    return not (not key.mottak_mail_read_allowed and mottak_sensitive)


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
        and await _agent_key_may_see_target(db, app, context, approval)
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
            query=approval.query,
            form=approval.form,
            files=approval.files,
        )
        can_inspect_target = has_permission(
            context.membership.role, Permission.LEDGER_READ
        ) or approval_targets._is_allowed_employee_target_path(context.company, approval.path)
        if approval.target_fingerprint is not None and can_inspect_target:
            key_owner_user_id = approval.key.user_id
            if key_owner_user_id == context.membership.user_id:
                key_owner_role: OrganizationRole | None = context.membership.role
            else:
                key_owner_role = await db.scalar(
                    select(CompanyMembership.role).where(
                        CompanyMembership.company_id == context.company.id,
                        CompanyMembership.user_id == key_owner_user_id,
                    )
                )
            current_fp = (
                await approval_fingerprints.compute_target_fingerprint(
                    db,
                    app,
                    context.company,
                    approval.method,
                    approval.path,
                    body=approval.body,
                    query=approval.query,
                    form=approval.form,
                    files=approval.files,
                    role=key_owner_role,
                    user_id=key_owner_user_id,
                )
                if key_owner_role is not None
                else None
            )
            if current_fp != approval.target_fingerprint:
                target.append(
                    localize_text(
                        "Advarsel: Grunnlaget er endret etter at forespørselen ble opprettet "
                        "og kan ikke godkjennes."
                    )
                )
    return build_response(approval, user_id=user_id, app=app, target=target)


async def read_and_validate_attachment(
    file: UploadFile,
    *,
    remaining: int,
) -> tuple[bytes, str]:
    """Stream and validate an approval upload without holding any DB row locks."""
    if remaining <= 0:
        raise ApprovalTooLargeError("forespørselen kan ikke bære flere filer")
    try:
        content = await approvals.read_upload_bounded(
            file,
            remaining=min(remaining, MAX_ATTACHMENT_BYTES),
            message="forespørselen kan ikke bære flere filer",
        )
    except ApprovalTooLargeError:
        if remaining > MAX_ATTACHMENT_BYTES:
            megabytes = MAX_ATTACHMENT_BYTES // (1024 * 1024)
            raise DocumentTooLargeError(f"filen er større enn {megabytes} MB") from None
        raise
    content_type = bilag_service.validate_document(content)
    return content, content_type


async def lock_approval_for_update(
    db: DbSession,
    *,
    company_id: int,
    approval_id: int,
) -> AgentApproval | None:
    """Lock an ``AgentApproval`` row ``FOR UPDATE`` and refresh its key & files."""
    row: AgentApproval | None = await db.scalar(
        select(AgentApproval)
        .where(AgentApproval.id == approval_id, AgentApproval.company_id == company_id)
        .options(
            selectinload(AgentApproval.key).selectinload(AgentKey.user),
            selectinload(AgentApproval.files),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return row


async def mark_approval_aborted(
    db: DbSession,
    *,
    company_id: int,
    approval_id: int,
) -> None:
    """Best-effort abort cleanup so a cancelled replay never stays wedged in ``RUNNING``."""
    try:
        await db.rollback()
        await db.execute(
            update(AgentApproval)
            .where(
                AgentApproval.id == approval_id,
                AgentApproval.company_id == company_id,
                AgentApproval.status == AgentApprovalStatus.RUNNING,
            )
            .values(
                status=AgentApprovalStatus.FAILED,
                result_status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
            .execution_options(synchronize_session=False)
        )
        await db.execute(
            update(AgentApprovalFile)
            .where(AgentApprovalFile.approval_id == approval_id)
            .values(content=None)
            .execution_options(synchronize_session=False)
        )
        await db.commit()
    except Exception:
        logger.warning(
            "Could not mark aborted approval %s as FAILED",
            approval_id,
            exc_info=True,
        )


def validate_approve_authorization(
    context: CompanyContext,
    approval: AgentApproval,
    declared: dict[str, Any],
    payload: ApproveRequest,
) -> None:
    """Verify the target route and caller's current role permit approving before mutating state.

    Runs BEFORE claiming ``RUNNING`` or enabling ``psd2_read_allowed`` /
    ``mottak_mail_read_allowed`` so a route that was closed to keys, or a user
    demoted to ``viewer``/``ansatt``, can never claim a stale approval or grant
    ongoing key flags from a request their current role may no longer execute.
    """
    raw_declared_scope = declared.get(KEY_SCOPE_EXTENSION)
    try:
        declared_scope = (
            AgentKeyScope(raw_declared_scope) if isinstance(raw_declared_scope, str) else None
        )
    except ValueError:
        declared_scope = None
    if declared_scope is None:
        raise NotForAgentKeysError("godkjenningen gjelder ikke dette endepunktet")

    required_scopes = [declared_scope]
    if not approval.scope:
        raise NotForAgentKeysError("godkjenningen gjelder ikke denne tilgangen")
    try:
        held_scope = AgentKeyScope(approval.scope)
    except ValueError:
        raise NotForAgentKeysError("godkjenningen gjelder ikke denne tilgangen") from None
    if held_scope not in required_scopes:
        required_scopes.append(held_scope)

    key_granted_scopes = approval.key.scope_set | approval.key.approval_scope_set
    role = context.membership.role
    for needed_scope in required_scopes:
        if needed_scope not in key_granted_scopes:
            raise MissingScopeError(
                f"nøkkelen har ikke tilgangen «{needed_scope.value}». Personen kan lage en ny "
                "nøkkel med mer tilgang under Innstillinger for selskapet → Tilgang i Myntos."
            )
        if not agent_keys.role_allows_scope(role, needed_scope):
            raise PermissionDeniedError(
                f"role '{role.value}' lacks permission for scope '{needed_scope.value}'"
            )

    is_psd2 = bool(approval.is_psd2 or declared.get(KEY_PSD2_EXTENSION) is True)
    is_mottak_mail = bool(
        approval.is_mottak_mail or declared.get(KEY_MOTTAK_MAIL_EXTENSION) is True
    )
    sends_out = declared.get(KEY_SEND_EXTENSION) is True
    can_read_books = has_permission(role, Permission.LEDGER_READ)
    if (sends_out and not can_read_books) or (
        not can_read_books
        and not approval_targets._is_allowed_employee_target_path(context.company, approval.path)
    ):
        raise PermissionDeniedError(
            f"role '{role.value}' lacks permission '{Permission.LEDGER_READ.value}'"
        )
    if payload.allow_psd2_future or payload.allow_mottak_mail_future:
        require_permission(role, Permission.LEDGER_READ)
    if payload.allow_psd2_future and (not is_psd2 or sends_out):
        raise InvalidAgentScopeError(
            "fremtidig banktilgang kan bare gis når du godkjenner en PSD2-forespørsel om bankdata"
        )
    if payload.allow_mottak_mail_future and (not is_mottak_mail or sends_out):
        raise InvalidAgentScopeError(
            "fremtidig e-postlesing kan bare gis når du godkjenner en forespørsel om å lese "
            "e-post i Innboks"
        )


async def grant_key_future_access(
    db: DbSession,
    *,
    company_id: int,
    key_id: int,
    allow_psd2_future: bool,
    allow_mottak_mail_future: bool,
) -> None:
    """Atomically enable future PSD2 or Mottatt-email access on an active, unexpired key."""
    values: dict[str, bool] = {}
    if allow_psd2_future:
        values["psd2_read_allowed"] = True
    if allow_mottak_mail_future:
        values["mottak_mail_read_allowed"] = True
    if not values:
        return
    now = utc_now()
    key_update = await db.execute(
        update(AgentKey)
        .where(
            AgentKey.id == key_id,
            AgentKey.company_id == company_id,
            AgentKey.revoked_at.is_(None),
            or_(AgentKey.expires_at.is_(None), AgentKey.expires_at > now),
        )
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    if getattr(key_update, "rowcount", 0) != 1:
        raise ApprovalNotPendingError("nøkkelen som ba om dette er stoppet")


async def commit_approval_outcome(
    db: DbSession,
    *,
    company_id: int,
    approval_id: int,
    outcome: approvals.Outcome,
) -> None:
    """Persist replay outcome and wipe approval attachment bytes before returning."""
    await db.execute(
        update(AgentApproval)
        .where(
            AgentApproval.id == approval_id,
            AgentApproval.company_id == company_id,
        )
        .values(
            status=AgentApprovalStatus.DONE if outcome.ok else AgentApprovalStatus.FAILED,
            result_status=outcome.status,
            result=outcome.result,
        )
        .execution_options(synchronize_session=False)
    )
    await db.execute(
        update(AgentApprovalFile)
        .where(AgentApprovalFile.approval_id == approval_id)
        .values(content=None)
        .execution_options(synchronize_session=False)
    )
    await db.commit()

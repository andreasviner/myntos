"""Requests that wait for a person's approval, from both ends.

**An agent's end** (or a program's: a key is the same thing to both): see what
it asked and how it went, withdraw it, add a receipt to a waiting payment, and
ask its person to file something to the state. Every one of these declares
``KEY_READ``, because none of them changes the books, and because a key that
may only *ask* to write must still be able to look after what it asked; a
waiting request about waiting requests would wait for ever.

**A person's end** is /godkjenning/: approve, which runs the request as the
key (:func:`myntos.auth.approvals.run`), or decline, with a reason the agent
can read. Neither declares a key scope. A key approving what keys ask would
make approval mean nothing (docs/agents-and-api.md rule 13). Approving
something that goes to Skatteetaten with the person's ID-porten login needs
that login first, and the response says which requests send anything out.

The mechanism is :mod:`myntos.auth.approvals`; the rules are rule 13.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Annotated, Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    File,
    Form,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from sqlalchemy import select, update

from myntos.api.deps import (
    KEY_APPROVAL_ATTACHMENTS_EXTENSION,
    KEY_ID_PORTEN_EXTENSION,
    KEY_READ,
    CompanyContext,
    CurrentCaller,
    CurrentCompany,
    CurrentUser,
    DbSession,
)
from myntos.api.files import file_response
from myntos.api.v1._altinn_inflight import run_uninterruptible
from myntos.api.v1.approvals_filing import (
    mva_filing_request as _mva_request,
)
from myntos.api.v1.approvals_filing import (
    settle_filings as _settle_filings,
)
from myntos.api.v1.approvals_filing import (
    skattemelding_filing_request as _skattemelding_request,
)
from myntos.api.v1.approvals_render import (
    build_response as _response,
)
from myntos.api.v1.approvals_render import (
    build_shown_response as _shown,
)
from myntos.api.v1.approvals_render import (
    commit_approval_outcome as _commit_approval_outcome,
)
from myntos.api.v1.approvals_render import (
    declared_operation as _declared,
)
from myntos.api.v1.approvals_render import (
    grant_key_future_access as _grant_key_future_access,
)
from myntos.api.v1.approvals_render import (
    id_porten_purpose as _id_porten_purpose,
)
from myntos.api.v1.approvals_render import (
    lock_approval_for_update as _lock_approval_for_update,
)
from myntos.api.v1.approvals_render import (
    mark_approval_aborted as _mark_approval_aborted,
)
from myntos.api.v1.approvals_render import (
    read_and_validate_attachment as _read_and_validate_attachment,
)
from myntos.api.v1.approvals_render import (
    validate_approve_authorization as _validate_approve_authorization,
)
from myntos.api.v1.approvals_schemas import (
    ApprovalResponse as ApprovalResponse,
)
from myntos.api.v1.approvals_schemas import (
    ApproveRequest as ApproveRequest,
)
from myntos.api.v1.approvals_schemas import (
    DeclineRequest as DeclineRequest,
)
from myntos.api.v1.approvals_schemas import (
    FilingRequest as FilingRequest,
)
from myntos.api.v1.skatt import has_usable_login
from myntos.auth import approval_fingerprints, approvals
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.bilag.models import sniff_content_type
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.identity.errors import (
    AgentAccessDisabledError,
    AgentKeyRequiredError,
    ApprovalChangedError,
    ApprovalNotFoundError,
    ApprovalNotPendingError,
    ApprovalTooLargeError,
    AttachmentsNotAcceptedError,
    FilingIsDoneOnThePageError,
    IdPortenLoginRequiredError,
    NotForAgentKeysError,
    NotYourAgentError,
)
from myntos.domain.identity.models import (
    AgentApproval,
    AgentApprovalFile,
    AgentApprovalKind,
    AgentApprovalStatus,
    AgentKey,
    FilingType,
    User,
)
from myntos.domain.notifications import service as notifications_service

logger = logging.getLogger(__name__)
router = APIRouter(tags=["godkjenning"])


def _may_see(approval: AgentApproval, caller: CurrentCaller, context: CompanyContext) -> bool:
    """A key sees its own; a person their keys'; a manager everybody's."""
    if caller.key is not None:
        return approval.key_id == caller.key.key.id
    if approval.key.user_id == context.membership.user_id:
        return True
    return has_permission(context.membership.role, Permission.MEMBER_MANAGE)


async def _visible(
    db: DbSession, caller: CurrentCaller, context: CompanyContext, approval_id: int
) -> AgentApproval:
    approval = await approvals.get_approval(
        db, company_id=context.company.id, approval_id=approval_id
    )
    if not _may_see(approval, caller, context):
        # The same 404 as an id that does not exist, as for keys.
        raise ApprovalNotFoundError("fant ingen slik forespørsel")
    return approval


def _require_pending(approval: AgentApproval) -> None:
    state = approvals.status_of(approval, now=utc_now())
    if state == "pending":
        return
    reasons = {
        "expired": "forespørselen ventet for lenge og har gått ut",
        "key_stopped": "nøkkelen som ba om dette er stoppet",
        "running": "forespørselen kjøres allerede",
    }
    raise ApprovalNotPendingError(reasons.get(state, "forespørselen er allerede avgjort"))


def _attachments_route(request: Request, approval: AgentApproval) -> str | None:
    """Where bilag added to this waiting request go once it has run, if anywhere."""
    target = _declared(request.app, approval).get(KEY_APPROVAL_ATTACHMENTS_EXTENSION)
    return target if isinstance(target, str) else None


def _user_id(caller: CurrentCaller, user: User) -> int | None:
    return None if caller.key is not None else user.id


# --- Reading ----------------------------------------------------------------------


@router.get("/companies/{company_id}/godkjenninger", openapi_extra=KEY_READ)
async def list_approvals(
    request: Request,
    context: CurrentCompany,
    caller: CurrentCaller,
    user: CurrentUser,
    db: DbSession,
    status_filter: Annotated[Literal["pending", "all"], Query(alias="status")] = "all",
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[ApprovalResponse]:
    """What keys asked to do and how it went, newest first («godkjenning»).

    A key whose person chose «spør meg først» for writing or posting does not
    do those things itself: each such call is stored, answered 202
    ``approval_pending``, and waits here until the person approves or declines
    it in Myntos. This lists those requests, and the requests to file
    (``POST …/godkjenninger/innsending``).

    With a key: only what this key asked. Signed in: what your own keys asked,
    and with ``member:manage`` everybody's. ``status=pending`` narrows it to
    what still waits (stored as waiting; a few of those may show as
    ``expired`` or ``key_stopped``). Paginate with ``limit`` (1-500, default
    100) and ``offset`` (default 0).

    ``status`` on each: ``pending`` waits; ``done`` ran and ``result`` is what
    the route answered (a voucher, an invoice); ``failed`` ran and was refused,
    ``result`` says why; ``declined`` (``decision_note`` may say why),
    ``withdrawn``, ``expired`` (not decided within 14 days) and
    ``key_stopped`` were never run. ``running`` is a request being run right
    now, or one that stopped mid-run; check the books before asking again.
    """
    if not has_permission(context.membership.role, Permission.LEDGER_READ):
        require_permission(context.membership.role, Permission.AGENT_KEY_CREATE)
    everyone = caller.key is None and has_permission(
        context.membership.role, Permission.MEMBER_MANAGE
    )
    await approvals.forget_files(db, company_id=context.company.id)
    found = await approvals.list_approvals(
        db,
        company_id=context.company.id,
        key_id=caller.key.key.id if caller.key is not None else None,
        user_id=None if caller.key is not None or everyone else user.id,
        pending_only=status_filter == "pending",
        limit=limit,
        offset=offset,
    )
    if has_permission(context.membership.role, Permission.LEDGER_READ):
        await _settle_filings(db, found)
        await db.flush()
    shown = [
        await _shown(db, request.app, context, item, user_id=_user_id(caller, user))
        for item in found
    ]
    if status_filter == "pending":
        shown = [item for item in shown if item.status == "pending"]
    return shown


@router.get("/companies/{company_id}/godkjenninger/{approval_id}", openapi_extra=KEY_READ)
async def get_approval(
    approval_id: int,
    request: Request,
    context: CurrentCompany,
    caller: CurrentCaller,
    user: CurrentUser,
    db: DbSession,
) -> ApprovalResponse:
    """One waiting or decided request: the address in ``Location`` on a 202.

    Ask this to learn how a request that answered 202 ``approval_pending``
    went. Not more than once a minute or so: a person approves when they get
    to it, which may be tomorrow. When ``status`` is ``done``, ``result`` is
    exactly what the route would have answered had the key been allowed to
    call it directly (for a payment: the voucher, with its ``id``), and
    ``attachments`` says how each bilag added to it fared.
    """
    if not has_permission(context.membership.role, Permission.LEDGER_READ):
        require_permission(context.membership.role, Permission.AGENT_KEY_CREATE)
    approval = await _visible(db, caller, context, approval_id)
    if has_permission(context.membership.role, Permission.LEDGER_READ):
        await _settle_filings(db, [approval])
        await db.flush()
    return await _shown(db, request.app, context, approval, user_id=_user_id(caller, user))


@router.get("/companies/{company_id}/godkjenninger/{approval_id}/fil", openapi_extra=KEY_READ)
async def get_approval_file(
    approval_id: int,
    context: CurrentCompany,
    caller: CurrentCaller,
    db: DbSession,
    file_id: Annotated[int, Query(alias="id")],
) -> Response:
    """Download a file sent with a waiting request: the receipt the person is asked about.

    Only while the request waits. Once it has run, the file is in the bilag
    archive (``GET /api/v1/companies/{company_id}/dokument/{attachment_id}``);
    declined or expired, it is gone. Either way this answers 404 then.

    The file is named by ``?id=`` rather than a second path segment, so the
    request stays the only sub-resource in the path, which is what the company
    wall is checked on (docs/company-isolation.md).
    """
    if not has_permission(context.membership.role, Permission.LEDGER_READ):
        require_permission(context.membership.role, Permission.AGENT_KEY_CREATE)
    approval = await _visible(db, caller, context, approval_id)
    if approvals.status_of(approval, now=utc_now()) != "pending":
        raise ApprovalNotFoundError("filen er ikke lagret her lenger")
    item = next((each for each in approval.files if each.id == file_id), None)
    if item is None or item.content is None:
        raise ApprovalNotFoundError("filen er ikke lagret her lenger")
    # The type is what the bytes are, never what the key said they were. A
    # held file keeps the Content-Type of the multipart part it came in, which
    # is the key's to choose, and this file is the one the person is asked to
    # open before approving: «kvittering.pdf» sent as text/html, served inline,
    # was a page of the key's own script running in the person's session. What
    # is not a document we take goes out as a download.
    sniffed = sniff_content_type(item.content)
    return file_response(
        item.content,
        media_type=sniffed or "application/octet-stream",
        filename=item.filename,
        disposition="inline" if sniffed else "attachment",
        fallback="vedlegg",
    )


# --- An agent's end ---------------------------------------------------------------


@router.delete(
    "/companies/{company_id}/godkjenninger/{approval_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=KEY_READ,
)
async def withdraw_approval(
    approval_id: int,
    context: CurrentCompany,
    caller: CurrentCaller,
    user: CurrentUser,
    db: DbSession,
) -> None:
    """Withdraw a request that still waits, so it can never run.

    For an agent that asked for the wrong thing, or asked twice: withdraw the
    one that should not happen, then ask again if it needs to. With a key, its
    own requests only; signed in, the key's person. Refused with 409
    ``approval_not_pending`` once it has been decided or has expired.
    """
    approval = await _visible(db, caller, context, approval_id)
    if caller.key is None and approval.key.user_id != user.id:
        raise NotYourAgentError("bare den som laget nøkkelen kan trekke tilbake det den ba om")
    _require_pending(approval)
    # Atomic conditional UPDATE matching approve() so a concurrent approval
    # cannot run while withdraw also reports success (or wipe files mid-run).
    claim = await db.execute(
        update(AgentApproval)
        .where(
            AgentApproval.id == approval.id,
            AgentApproval.company_id == context.company.id,
            AgentApproval.status == AgentApprovalStatus.PENDING,
        )
        .values(
            status=AgentApprovalStatus.WITHDRAWN,
            decided_at=utc_now(),
            decided_by_user_id=None if caller.key is not None else user.id,
        )
        .execution_options(synchronize_session=False)
    )
    if getattr(claim, "rowcount", 0) != 1:
        raise ApprovalNotPendingError("forespørselen ble avgjort i samme øyeblikk et annet sted")
    await db.execute(
        update(AgentApprovalFile)
        .where(AgentApprovalFile.approval_id == approval.id)
        .values(content=None)
        .execution_options(synchronize_session=False)
    )


@router.post(
    "/companies/{company_id}/godkjenninger/{approval_id}/vedlegg",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=KEY_READ,
)
async def add_attachment(
    approval_id: int,
    request: Request,
    context: CurrentCompany,
    caller: CurrentCaller,
    user: CurrentUser,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    filename: Annotated[str | None, Form()] = None,
) -> ApprovalResponse:
    """Add a bilag (a receipt, an invoice: a PDF or a photo) to a payment that waits for approval.

    A payment posted with a key that may only ask to post is not a voucher
    yet, so there is nothing to attach a document to with
    ``POST /api/v1/companies/{company_id}/cashflow/{voucher_id}/dokument``.
    Add it here instead: the person sees it beside the payment when they
    decide, and it goes into the bilag archive on the new voucher when the
    payment runs. Accepted only on requests whose route makes a voucher that
    documents belong to (409 ``attachments_not_accepted`` otherwise); the same
    file checks as the archive (415 ``unsupported_document``, 413
    ``document_too_large``).
    """
    require_permission(context.membership.role, Permission.AGENT_KEY_CREATE)
    approval = await _visible(db, caller, context, approval_id)
    if caller.key is None and approval.key.user_id != user.id:
        raise NotYourAgentError("bare den som laget nøkkelen kan legge til i det den ba om")
    _require_pending(approval)
    if _attachments_route(request, approval) is None:
        raise AttachmentsNotAcceptedError(
            "denne forespørselen lager ikke et bilag som dokumenter kan legges ved"
        )
    if (
        len(approval.files) >= approvals.MAX_APPROVAL_FILES
        or sum(1 for item in approval.files if item.attach) >= approvals.MAX_APPROVAL_ATTACHMENTS
    ):
        raise ApprovalTooLargeError("forespørselen kan ikke bære flere filer")
    max_bytes = get_settings().agent_approval_max_bytes
    initial_stored = (
        sum(item.size for item in approval.files)
        + len(approval.body or b"")
        + len((approval.form or "").encode("utf-8"))
    )
    content, content_type = await _read_and_validate_attachment(
        file, remaining=max_bytes - initial_stored
    )
    # Lock AgentApproval FOR UPDATE after streaming/validating so concurrent uploads cannot
    # exceed agent_approval_max_bytes and concurrent approve/decline/withdraw cannot orphan bytes.
    locked = await _lock_approval_for_update(
        db, company_id=context.company.id, approval_id=approval_id
    )
    if locked is None or not _may_see(locked, caller, context):
        raise ApprovalNotFoundError("fant ingen slik forespørsel")
    if caller.key is None and locked.key.user_id != user.id:
        raise NotYourAgentError("bare den som laget nøkkelen kan legge til i det den ba om")
    _require_pending(locked)
    if (
        len(locked.files) >= approvals.MAX_APPROVAL_FILES
        or sum(1 for item in locked.files if item.attach) >= approvals.MAX_APPROVAL_ATTACHMENTS
    ):
        raise ApprovalTooLargeError("forespørselen kan ikke bære flere filer")
    stored = (
        sum(item.size for item in locked.files)
        + len(locked.body or b"")
        + len((locked.form or "").encode("utf-8"))
    )
    if stored + len(content) > max_bytes:
        raise ApprovalTooLargeError("forespørselen kan ikke bære flere filer")
    locked.files.append(
        AgentApprovalFile(
            field="file",
            attach=True,
            filename=(filename or file.filename or "bilag")[:255],
            content_type=content_type,
            size=len(content),
            content=content,
        )
    )
    await db.flush()
    return await _shown(db, request.app, context, locked, user_id=_user_id(caller, user))


@router.post("/companies/{company_id}/godkjenninger/innsending", openapi_extra=KEY_READ)
async def request_filing(
    payload: FilingRequest,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    caller: CurrentCaller,
    user: CurrentUser,
    db: DbSession,
) -> ApprovalResponse:
    """Ask the person to file something to the state: an MVA-melding or the skattemelding.

    For a key without ``post``. A key with it can send the check and the
    filing itself (``POST /api/v1/companies/{company_id}/skattemelding/kontroll``
    and the MVA routes alike), and each waits for the person's approval, which
    runs it with their ID-porten login (docs/agents-and-api.md rule 5). This
    one only asks: the agent prepares (``GET
    /api/v1/companies/{company_id}/mva/termin``, ``GET
    /api/v1/companies/{company_id}/skattemelding``), and the request goes on
    the person's «Godkjenning» page with a link to the page where they log
    in, check and send it themselves. It is marked ``done`` once it has been
    filed, by anyone.

    ``type`` is ``mva_melding`` or ``skattemelding``. For ``mva_melding``,
    ``aar`` and ``termin`` name the period as the MVA page does («3. termin
    2026»), and ``naering`` the melding (``alminnelig`` or ``primaernaering``)
    for a company that files two; the main one when left out. For
    ``skattemelding``, ``aar`` is the income year and ``termin`` and
    ``naering`` are left out. Send the reason in the ``Myntos-Note`` header.
    Asking again for something that already waits returns the request that
    waits. An MVA request is also marked ``done`` when the person records the
    termin as filed from another program.

    Refused: 409 ``already_filed`` for something filed already; for
    ``mva_melding``, 409 ``filed_elsewhere`` for a termin recorded as filed
    from another program, 409 ``period_not_over`` before the termin has ended,
    409 ``not_vat_registered`` for a company that files no MVA-melding, 422
    ``invalid_period`` for a termin that does not exist or is left out, 422
    ``unknown_naering`` for a melding the company does not file; for
    ``skattemelding``, 422 ``skattemelding_year_not_supported`` for a year
    Myntos cannot file or one not over yet. Only with a key (403
    ``agent_key_required``): a person files on the page.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    if caller.key is None:
        raise AgentKeyRequiredError("en person sender det selv, på siden der det sendes")
    company = context.company
    if payload.type is FilingType.SKATTEMELDING:
        year, period, category = await _skattemelding_request(db, company, payload)
        label = f"at du sender skattemeldingen for {year}"
    else:
        year, period, category, label = await _mva_request(db, company, payload)

    waiting = await db.scalar(
        select(AgentApproval)
        .join(AgentKey, AgentKey.id == AgentApproval.key_id)
        .where(
            AgentApproval.company_id == company.id,
            AgentApproval.key_id == caller.key.key.id,
            AgentKey.revoked_at.is_(None),
            AgentApproval.kind == AgentApprovalKind.FILING,
            AgentApproval.status == AgentApprovalStatus.PENDING,
            AgentApproval.filing_type == payload.type.value,
            AgentApproval.filing_year == year,
            AgentApproval.filing_period.is_(None)
            if period is None
            else AgentApproval.filing_period == period,
            AgentApproval.filing_category.is_(None)
            if category is None
            else AgentApproval.filing_category == category,
            AgentApproval.expires_at > utc_now(),
        )
    )
    if waiting is None:
        await approvals.enforce_pending_limits(db, company_id=company.id, key_id=caller.key.key.id)
        now = utc_now()
        waiting = AgentApproval(
            company_id=company.id,
            key_id=caller.key.key.id,
            kind=AgentApprovalKind.FILING,
            status=AgentApprovalStatus.PENDING,
            scope="",
            label=label,
            note=approvals.read_note(request.headers.get(approvals.NOTE_HEADER)),
            method="",
            path="",
            query="",
            filing_type=payload.type.value,
            filing_year=year,
            filing_period=period,
            filing_category=category,
            created_at=now,
            expires_at=now + timedelta(days=get_settings().agent_approval_lifetime_days),
            files=[],
        )
        db.add(waiting)
        await db.flush()
        await notifications_service.schedule_agent_approval_push(
            db,
            request,
            background,
            user_id=caller.key.key.user_id,
            company_id=company.id,
            approval_id=waiting.id,
        )
    approval = await approvals.get_approval(db, company_id=company.id, approval_id=waiting.id)
    return _response(approval, user_id=None, app=request.app)


# --- A person's end ---------------------------------------------------------------


@router.post("/companies/{company_id}/godkjenninger/{approval_id}/godkjenn")
async def approve(
    approval_id: int,
    payload: ApproveRequest,
    request: Request,
    context: CurrentCompany,
    caller: CurrentCaller,
    user: CurrentUser,
    db: DbSession,
) -> ApprovalResponse:
    """Approve what a key asked, and run it now, as the key.

    Only the key's own person, signed in: the key works with their
    permissions and registers in their name, so the yes has to be theirs (403
    ``not_your_agent`` for anybody else). The request is sent exactly as the
    key sent it, through every check its route makes, against the books as
    they are now; it can still be refused then, and the answer says so
    (``status`` ``failed``, ``result`` the refusal). A voucher it posts says
    «via» the key, like one the key had posted itself.

    A request that sends something out of Myntos with the person's ID-porten
    login (a check or a filing with Skatteetaten) needs that login now: 409
    ``id_porten_login_required`` until they hold one, and the request still
    waits. It then goes with their login, as if they had pressed the button on
    the page themselves.

    A request to file is not approved here: the person files on the MVA page,
    and the request is marked done when they have (409
    ``filing_is_done_on_the_page``). No key may call this (rule 13).

    ``files`` names every file the person was shown with it. A key may add a
    receipt to what waits at any moment, so a request that carries other files
    than those is refused with 409 ``approval_changed``, still waits, and is to
    be looked at again: a yes covers what was on the screen, and nothing the
    key added after that. Likewise, if the underlying document or record named
    by the request (for example a draft invoice or quote) was modified after
    the approval request was created, approval is refused with 409
    ``approval_target_changed`` so the agent must submit a fresh request.

    For a PSD2 bank-data approval (``is_psd2=true`` and ``sends_out=false``),
    setting ``allow_psd2_future=true`` also enables ongoing PSD2 bank access on
    the key so future PSD2 bank-data fetches run without waiting for approval
    until disabled under Innstillinger → Tilgang. Likewise, for a Mottatt
    email-read approval (``is_mottak_mail=true`` and ``sends_out=false``),
    setting ``allow_mottak_mail_future=true`` enables ongoing direct Mottatt
    email reading on the key until disabled under Innstillinger → Tilgang.
    Refused with 422 ``invalid_agent_scope`` on mismatched or outbound
    ``sends_out`` requests.
    """
    approval = await _lock_approval_for_update(
        db, company_id=context.company.id, approval_id=approval_id
    )
    if approval is None or not _may_see(approval, caller, context):
        raise ApprovalNotFoundError("fant ingen slik forespørsel")
    if approval.kind is AgentApprovalKind.FILING:
        raise FilingIsDoneOnThePageError(
            "en mva-melding sender du selv på MVA-siden, med din egen ID-porten-innlogging"
        )
    if approval.key.user_id != user.id:
        raise NotYourAgentError(
            f"bare {approval.key.user.full_name}, som laget nøkkelen, kan godkjenne det den ber om"
        )
    require_permission(context.membership.role, Permission.AGENT_KEY_CREATE)
    if not context.company.agent_access_enabled:
        raise AgentAccessDisabledError("selskapet har slått av nøkler for KI-agenter og API")
    _require_pending(approval)
    app = request.app
    # Validate route openness, key scopes, caller's current role permissions,
    # and future-access flags BEFORE checking files or computing live target
    # fingerprints so demoted users (viewer/ansatt) or closed endpoints get 403
    # immediately and cannot use 409 approval_target_changed as a mutation oracle.
    matched = approvals.match_operation(app, approval.method, approval.path)
    if matched is None:
        raise NotForAgentKeysError("godkjenningen gjelder ikke dette endepunktet")
    route_template, declared = matched
    _validate_approve_authorization(context, approval, declared, payload)
    # Against the files loaded here, which are the ones Claimed.of copies below
    # and the run sends, so a file added after this check is not run either.
    if sorted(payload.files) != sorted(item.id for item in approval.files):
        raise ApprovalChangedError(
            "forespørselen har fått andre filer enn dem du så. Se over den igjen før du godkjenner."
        )
    if approval.target_fingerprint is not None:
        current_fp = await approval_fingerprints.compute_target_fingerprint(
            db,
            app,
            context.company,
            approval.method,
            approval.path,
            body=approval.body,
            query=approval.query,
            form=approval.form,
            files=approval.files,
            role=context.membership.role,
            user_id=context.membership.user_id,
        )
        if current_fp != approval.target_fingerprint:
            raise approval_fingerprints.ApprovalTargetChangedError(
                "grunnlaget for forespørselen er endret etter at den ble sendt til godkjenning. "
                "Avvis denne forespørselen og be agenten sende en ny forespørsel."
            )
    if declared.get(KEY_ID_PORTEN_EXTENSION) is True:
        purpose = _id_porten_purpose(declared)
        usable = (
            await has_usable_login(db, user, purpose=purpose)
            if purpose is not None
            else await has_usable_login(db, user)
        )
        if not usable:
            raise IdPortenLoginRequiredError(
                "dette sendes til Skatteetaten med din egen ID-porten-innlogging. Logg inn med "
                "ID-porten, og godkjenn så igjen."
            )
    attach_target = declared.get(KEY_APPROVAL_ATTACHMENTS_EXTENSION)
    claimed = approvals.Claimed.of(
        approval,
        attach_target if isinstance(attach_target, str) else None,
        route_template=route_template,
    )

    # Claimed and committed before it runs, so a second press, or a second tab,
    # finds it running and runs nothing. The run is its own request with its
    # own transaction (myntos.auth.approvals), so nothing here may hold the
    # database while it goes.
    claim = await db.execute(
        update(AgentApproval)
        .where(
            AgentApproval.id == approval.id,
            AgentApproval.company_id == context.company.id,
            AgentApproval.status == AgentApprovalStatus.PENDING,
        )
        .values(
            status=AgentApprovalStatus.RUNNING,
            decided_at=utc_now(),
            decided_by_user_id=user.id,
        )
        .execution_options(synchronize_session=False)
    )
    if getattr(claim, "rowcount", 0) != 1:
        raise ApprovalNotPendingError("forespørselen ble avgjort i samme øyeblikk et annet sted")
    await _grant_key_future_access(
        db,
        company_id=approval.company_id,
        key_id=approval.key_id,
        allow_psd2_future=payload.allow_psd2_future,
        allow_mottak_mail_future=payload.allow_mottak_mail_future,
    )
    await db.commit()

    try:
        outcome = await approvals.run(app, claimed)
    except BaseException:
        # Never leave an approval wedged in RUNNING (or retain uploaded bytes)
        # if the client cancels mid-replay or the server shuts down.
        await run_uninterruptible(
            _mark_approval_aborted(
                db,
                company_id=claimed.company_id,
                approval_id=claimed.replay.approval_id,
            )
        )
        raise

    # Persist DONE/FAILED and wipe held upload bytes durably before returning so
    # client disconnect right after replay never leaves the row wedged in RUNNING.
    await run_uninterruptible(
        _commit_approval_outcome(
            db,
            company_id=claimed.company_id,
            approval_id=claimed.replay.approval_id,
            outcome=outcome,
        )
    )
    fresh = await approvals.get_approval(
        db, company_id=claimed.company_id, approval_id=claimed.replay.approval_id, reload=True
    )
    return _response(fresh, user_id=user.id, app=request.app)


@router.post("/companies/{company_id}/godkjenninger/{approval_id}/avvis")
async def decline(
    approval_id: int,
    payload: DeclineRequest,
    request: Request,
    context: CurrentCompany,
    caller: CurrentCaller,
    user: CurrentUser,
    db: DbSession,
) -> ApprovalResponse:
    """Decline what a key asked. It never runs, and the agent can read why.

    The key's person, or somebody with ``member:manage``, who may clear a
    colleague's agent's requests the way they may stop a colleague's key. No
    key may call this (rule 13).
    """
    approval = await _visible(db, caller, context, approval_id)
    if approval.key.user_id != user.id and not has_permission(
        context.membership.role, Permission.MEMBER_MANAGE
    ):
        raise NotYourAgentError("bare den som laget nøkkelen kan avvise det den ber om")
    _require_pending(approval)
    note = " ".join((payload.note or "").split())
    # Atomic conditional UPDATE matching approve(): if another request just
    # claimed the row for execution, return 409 instead of reporting declined
    # while the approved action runs.
    claim = await db.execute(
        update(AgentApproval)
        .where(
            AgentApproval.id == approval.id,
            AgentApproval.company_id == context.company.id,
            AgentApproval.status == AgentApprovalStatus.PENDING,
        )
        .values(
            status=AgentApprovalStatus.DECLINED,
            decided_at=utc_now(),
            decided_by_user_id=user.id,
            decision_note=note or None,
        )
        .execution_options(synchronize_session=False)
    )
    if getattr(claim, "rowcount", 0) != 1:
        raise ApprovalNotPendingError("forespørselen ble avgjort i samme øyeblikk et annet sted")
    await db.execute(
        update(AgentApprovalFile)
        .where(AgentApprovalFile.approval_id == approval.id)
        .values(content=None)
        .execution_options(synchronize_session=False)
    )
    fresh = await approvals.get_approval(
        db, company_id=context.company.id, approval_id=approval.id, reload=True
    )
    return _response(fresh, user_id=user.id, app=request.app)

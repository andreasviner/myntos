"""Requests a key may only ask for: held at the gate, run when its person says yes.

The rules are docs/agents-and-api.md rule 13; this module is the mechanism.

A person decides, per key, which of ``write`` and ``post`` the agent (or the
program: a key is the same thing to both) may do on its own and which it may
only ask for. A request needing one it may only ask for is stopped in the gate
(:func:`myntos.api.deps.get_caller`) before the route runs, stored whole
(:func:`hold`) and answered 202. When the key's person approves it on
/godkjenning/, it is sent again, through the whole application, as the key
(:func:`run`). Every check the route makes is made then, against the books as
they are then; the voucher it posts says «via» the key like any other; and
nothing here has to know what any route does.

That last point is the design. The alternative was a description of each
action ("post a payment of 1 250 kr to 6800") and code to carry each one out,
which is a second implementation of every route that writes, and the one the
person approved would be the one that drifted from the one that runs.

**The replay is recognised by a key in the ASGI scope** (:data:`REPLAY_SCOPE`),
never by a header. A scope key is set by whoever calls the application, and
from outside that is the server, which never sets it; a header is set by the
client, and a header that said "this was approved" would be the first thing a
stolen key sent.
"""

from __future__ import annotations

import base64
import email.message
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, NoReturn
from urllib.parse import parse_qsl, quote, unquote

import httpx
from fastapi import Request
from fastapi import params as fastapi_params
from fastapi.dependencies.utils import request_body_to_args, request_params_to_args
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from starlette.datastructures import FormData, UploadFile
from starlette.formparsers import MultiPartException
from starlette.types import ASGIApp, Receive, Scope, Send

from myntos.api.psd2_gate import parse_int_path_param
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.domain.identity.errors import (
    ApprovalNotFoundError,
    ApprovalTooLargeError,
    TooManyPendingApprovalsError,
)
from myntos.domain.identity.models import (
    AgentApproval,
    AgentApprovalFile,
    AgentApprovalKind,
    AgentApprovalStatus,
    AgentKey,
    AgentKeyScope,
    CompanyMembership,
    OrganizationRole,
)
from myntos.domain.ledger.models import Company

logger = logging.getLogger(__name__)

# Where a replayed request carries the approval it runs for. See the module
# docstring for why this is a scope key and not a header.
REPLAY_SCOPE = "myntos.approved_request"

# The agent's one sentence for the person: what it is doing and why.
NOTE_HEADER = "Myntos-Note"
_NOTE_LENGTH = 500

# What is kept of a route's answer, for the agent to read afterwards. The
# answers that matter (a voucher, an invoice) are a few kilobytes.
_RESULT_LENGTH = 64 * 1024
# Read chunk size for bounded UploadFile streaming.
_UPLOAD_CHUNK_BYTES = 64 * 1024
# Framing allowance above ``agent_approval_max_bytes`` for raw multipart wire
# headers/boundaries before MultiPartParser runs (actual extracted files +
# JSON form are still strictly capped at ``agent_approval_max_bytes``).
_MULTIPART_OVERHEAD_BYTES = 256 * 1024
# Hard caps matching ApproveRequest.files (max_length=500) and preventing
# replay amplification via POST .../godkjenninger/{id}/vedlegg.
MAX_APPROVAL_FILES = 500
MAX_APPROVAL_ATTACHMENTS = 20
# Column length caps matching AgentApproval (path VARCHAR(512), query VARCHAR(2048),
# content_type VARCHAR(255)) so oversized metadata fails cleanly with 413 on PostgreSQL.
_MAX_PATH_LENGTH = 512
_MAX_QUERY_LENGTH = 2048
_MAX_CONTENT_TYPE_LENGTH = 255
_TOO_LARGE_MSG = (
    "forespørselen er for stor til å vente på godkjenning. Del den opp, for eksempel "
    "ett bilag om gangen."
)


@dataclass(frozen=True)
class Replay:
    """The approval a replayed request runs for, and the exact target it may hit."""

    approval_id: int
    key_id: int
    company_id: int
    method: str
    path: str
    route_template: str | None = None
    scope: str | None = None
    is_psd2: bool = False
    is_mottak_mail: bool = False


async def read_upload_bounded(
    upload: UploadFile, *, remaining: int, message: str = _TOO_LARGE_MSG
) -> bytes:
    """Read an uploaded file incrementally, stopping as soon as ``remaining`` is exceeded."""
    if remaining < 0:
        raise ApprovalTooLargeError(message)
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(_UPLOAD_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > remaining:
            raise ApprovalTooLargeError(message)
        chunks.append(chunk)
    return b"".join(chunks)


async def enforce_pending_limits(db: AsyncSession, *, company_id: int, key_id: int) -> None:
    """Refuse new pending approvals when the key or company is already at capacity."""
    settings = get_settings()
    now = utc_now()
    if settings.agent_approval_max_pending_per_key > 0:
        per_key = int(
            await db.scalar(
                select(func.count(AgentApproval.id)).where(
                    AgentApproval.company_id == company_id,
                    AgentApproval.key_id == key_id,
                    AgentApproval.status == AgentApprovalStatus.PENDING,
                    AgentApproval.expires_at > now,
                )
            )
            or 0
        )
        if per_key >= settings.agent_approval_max_pending_per_key:
            raise TooManyPendingApprovalsError(
                "denne nøkkelen har for mange forespørsler som venter på godkjenning. "
                "Vent til noen er behandlet eller trekk tilbake gamle forespørsler."
            )
    if settings.agent_approval_max_pending_per_company > 0:
        per_company = int(
            await db.scalar(
                select(func.count(AgentApproval.id))
                .join(AgentKey, AgentKey.id == AgentApproval.key_id)
                .where(
                    AgentApproval.company_id == company_id,
                    AgentApproval.status == AgentApprovalStatus.PENDING,
                    AgentApproval.expires_at > now,
                    AgentKey.revoked_at.is_(None),
                    or_(AgentKey.expires_at.is_(None), AgentKey.expires_at > now),
                )
            )
            or 0
        )
        if per_company >= settings.agent_approval_max_pending_per_company:
            raise TooManyPendingApprovalsError(
                "selskapet har for mange forespørsler som venter på godkjenning. "
                "Behandle eller avvis ventende forespørsler før nye opprettes."
            )


class ApprovalHeld(Exception):  # noqa: N818 - not an error: the request is stored and waiting
    """Raised by the gate once a request has been stored to wait, and answered 202.

    An exception because the gate is a dependency and a dependency cannot
    answer; it can only let the route run or stop it.
    """

    def __init__(self, approval: AgentApproval) -> None:
        super().__init__(approval.id)
        self.approval_id = approval.id
        self.company_id = approval.company_id
        self.expires_at = approval.expires_at


def read_note(raw: str | None) -> str | None:
    """The agent's sentence from ``Myntos-Note``, readable whatever it sent.

    The skill asks for percent-encoded UTF-8, because a header is Latin-1 on
    the wire and «føre» is not ASCII. Plenty of HTTP clients send the UTF-8
    bytes raw instead, which arrive here as Latin-1 mojibake; those are put
    back. One line, cut short: it is shown in a list.
    """
    if raw is None:
        return None
    try:
        text = raw.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        text = raw
    text = " ".join(unquote(text).split())
    return text[:_NOTE_LENGTH] or None


# --- Holding ----------------------------------------------------------------------


async def _read_body_bounded(request: Request, *, max_bytes: int, message: str) -> bytes:
    """Read a request body stream incrementally, stopping as soon as ``max_bytes`` is exceeded."""
    chunks: list[bytes] = []
    used = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        used += len(chunk)
        if used > max_bytes:
            raise ApprovalTooLargeError(message)
        chunks.append(chunk)
    return b"".join(chunks)


def _multipart_request_from_bytes(request: Request, raw_wire: bytes) -> Request:
    """Build a replayable ``Request`` over already-bounded raw multipart wire bytes."""
    sent = False

    async def _receive() -> dict[str, Any]:
        nonlocal sent
        body = b"" if sent else raw_wire
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(request.scope, receive=_receive)


def is_json_content_type(raw: str | None) -> bool:
    """Return True only when FastAPI's strict content-type check treats ``raw`` as JSON."""
    if not raw:
        return False
    msg = email.message.Message()
    msg["content-type"] = raw
    return msg.get_content_maintype() == "application" and (
        (sub := msg.get_content_subtype()) == "json" or sub.endswith("+json")
    )


async def _received_body(
    request: Request, route: APIRoute, *, raw_body: bytes | None = None
) -> Any:
    """The body as FastAPI hands it to its validation, read the way it reads it."""
    field = route.body_field
    raw_ct = request.headers.get("content-type")
    content_type = (raw_ct or "").split(";")[0].strip().lower()
    if field is not None and isinstance(field.field_info, fastapi_params.Form):
        if raw_body is None:
            try:
                return await request.form()
            except MultiPartException as exc:
                raise RequestValidationError(
                    [{"type": "multipart_invalid", "loc": ("body",), "msg": "Invalid multipart"}]
                ) from exc
        if content_type == "application/x-www-form-urlencoded":
            items: list[tuple[str, str | UploadFile]] = list(
                parse_qsl(raw_body.decode("latin-1"), keep_blank_values=True)
            )
            return FormData(items)
        return FormData()
    raw = await request.body() if raw_body is None else raw_body
    if not raw:
        return None
    if is_json_content_type(raw_ct):
        try:
            return await request.json() if raw_body is None else json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError) as exc:
            err = [{"type": "json_invalid", "loc": ("body",), "msg": "JSON decode error"}]
            raise RequestValidationError(err) from exc
    return raw


def _iter_dependant_path_params(dependant: Any) -> list[Any]:
    """Collect all path parameters declared on ``dependant`` and nested sub-dependencies."""
    seen: set[int] = set()
    params: list[Any] = []
    stack = [dependant] if dependant is not None else []
    while stack:
        current = stack.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        params.extend(getattr(current, "path_params", ()) or ())
        stack.extend(getattr(current, "dependencies", ()) or ())
    return params


def _is_canonical_unsigned_int_segment(raw: str) -> bool:
    """Return True only for canonical base-10 non-negative integers (reject ``+5``, ``005``)."""
    return bool(raw) and raw.isascii() and raw.isdigit() and not (len(raw) > 1 and raw[0] == "0")


async def _refuse_what_would_be_refused(
    request: Request, route: APIRoute, *, raw_body: bytes | None = None
) -> None:
    """Answer 422 now for a request that would answer 422 when it ran.

    The gate is a dependency, and FastAPI resolves dependencies before it
    validates the route's own parameters and body, so without this a request
    with a misspelt field would be stored, answered 202, shown to the person,
    approved, and only then refused. The agent would learn of its typo a day
    later, from the person. So the route's own parameters are validated here
    the way FastAPI is about to, with the same functions.

    ``request_body_to_args`` and ``_embed_body_fields`` are FastAPI's
    internals. The version is pinned in uv.lock, and
    ``test_a_malformed_request_is_refused_not_held`` fails if an upgrade moves
    them.
    """
    dependant = route.dependant
    errors: list[Any] = []
    # Reject non-canonical integer path parameters (such as "+123", "005", or
    # "%20123%20") across the route AND its sub-dependencies so FastAPI's lax
    # int coercion cannot bypass strict canonical path matching on replay.
    checked_aliases: set[str] = set()
    for param in _iter_dependant_path_params(dependant):
        annotation = getattr(param.field_info, "annotation", None) or getattr(param, "type_", None)
        if annotation is int and param.alias not in checked_aliases:
            checked_aliases.add(param.alias)
            raw_param = request.path_params.get(param.alias)
            if isinstance(raw_param, str) and not _is_canonical_unsigned_int_segment(raw_param):
                errors.append(
                    {
                        "type": "int_parsing",
                        "loc": ("path", param.alias),
                        "msg": "path parameter must be a canonical unsigned integer",
                    }
                )
    _, found = request_params_to_args(dependant.path_params, request.path_params)
    errors.extend(found)
    _, found = request_params_to_args(dependant.query_params, request.query_params)
    errors.extend(found)
    if dependant.body_params:
        _, found = await request_body_to_args(
            body_fields=dependant.body_params,
            received_body=await _received_body(request, route, raw_body=raw_body),
            embed_body_fields=route._embed_body_fields,
        )
        errors.extend(found)
    if errors:
        raise RequestValidationError(errors)


def _canonical_approval_path(request: Request) -> str:
    """Canonicalize integer path parameters so ``/042`` and ``/+42`` match ``/42``.

    Handles FastAPI 0.135+ ``_IncludedRouter`` where ``scope["route"].path``
    omits the outer router prefix (for example ``/api/v1``) by suffix-aligning
    the template against ``scope["path"]`` and verifying every literal segment
    matches before canonicalizing integer parameters from the route and all
    nested sub-dependencies.
    """
    raw_path = str(request.scope["path"])
    route = request.scope.get("route")
    template = getattr(route, "path", None)
    if not isinstance(template, str):
        return raw_path
    dependant = getattr(route, "dependant", None)
    int_params: set[str] = set()
    for field in _iter_dependant_path_params(dependant):
        annotation = getattr(getattr(field, "field_info", None), "annotation", None) or getattr(
            field, "type_", None
        )
        if annotation is int:
            name = getattr(field, "alias", None) or getattr(field, "name", None)
            if isinstance(name, str):
                int_params.add(name)
    if not int_params:
        return raw_path

    trailing_slash = raw_path.endswith("/") and len(raw_path) > 1
    raw_clean = raw_path.rstrip("/") if trailing_slash else raw_path
    tpl_clean = template.rstrip("/") if len(template) > 1 else template
    if not tpl_clean or tpl_clean == "/":
        return raw_path

    raw_segs = raw_clean.lstrip("/").split("/")
    tpl_segs = tpl_clean.lstrip("/").split("/")
    offset = len(raw_segs) - len(tpl_segs)
    if offset < 0:
        return raw_path

    # Verify every literal segment matches at the aligned suffix before rewriting.
    for tpl_seg, raw_seg in zip(tpl_segs, raw_segs[offset:], strict=True):
        if not (tpl_seg.startswith("{") and tpl_seg.endswith("}")) and tpl_seg != raw_seg:
            return raw_path

    out: list[str] = list(raw_segs[:offset])
    for tpl_seg, raw_seg in zip(tpl_segs, raw_segs[offset:], strict=True):
        if tpl_seg.startswith("{") and tpl_seg.endswith("}"):
            param_name = tpl_seg[1:-1].split(":", 1)[0]
            if param_name in int_params:
                parsed = parse_int_path_param(raw_seg)
                if parsed is not None:
                    out.append(str(parsed))
                    continue
        out.append(raw_seg)
    return "/" + "/".join(out) + ("/" if trailing_slash else "")


async def hold(
    request: Request,
    db: AsyncSession,
    key: AgentKey,
    *,
    scope: AgentKeyScope,
    label: str,
    is_psd2: bool = False,
    is_mottak_mail: bool = False,
    role: OrganizationRole | None = None,
) -> NoReturn:
    """Store this request to wait for the key's person, and answer 202.

    Committed before the answer, because the request's own transaction rolls
    back with the exception that ends it.
    """
    settings = get_settings()
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared = int(content_length.strip())
        except ValueError:
            declared = 0
        if declared > settings.agent_approval_max_bytes:
            raise ApprovalTooLargeError(_TOO_LARGE_MSG)

    raw_content_type = request.headers.get("content-type")
    media_type = ""
    content_type: str | None = None
    if raw_content_type is not None:
        media, sep, rest = raw_content_type.partition(";")
        media_type = media.strip().lower()
        content_type = media_type + (sep + rest if sep else "")
        if len(content_type) > _MAX_CONTENT_TYPE_LENGTH:
            raise ApprovalTooLargeError(_TOO_LARGE_MSG)
    canonical_path = _canonical_approval_path(request)
    query_str = request.scope.get("query_string", b"").decode("latin-1")
    if len(canonical_path) > _MAX_PATH_LENGTH or len(query_str) > _MAX_QUERY_LENGTH:
        raise ApprovalTooLargeError(_TOO_LARGE_MSG)

    route = request.scope.get("route")
    is_form_route = (
        isinstance(route, APIRoute)
        and route.body_field is not None
        and isinstance(route.body_field.field_info, fastapi_params.Form)
    )
    # FastAPI's get_request_handler calls ``await request.form()`` (consuming
    # ``request.stream()`` without setting ``request._body``) BEFORE running
    # dependencies on Form/File routes, including for ``application/x-www-form-urlencoded``.
    # Reuse that parsed ``FormData`` when present so ``hold()`` never crashes with
    # ``RuntimeError("Stream consumed")``; when unconsumed, bound raw wire bytes
    # BEFORE parsing multipart and close the temporary ``FormData`` in ``finally:``.
    already_parsed_form = getattr(request, "_form", None)
    has_parsed_form = isinstance(already_parsed_form, FormData)
    use_form = has_parsed_form or (
        media_type == "multipart/form-data" and (is_form_route or not isinstance(route, APIRoute))
    )
    pre_read_body: bytes | None = None
    form_request = request
    close_form_after = False
    if use_form:
        if not has_parsed_form:
            overhead = min(
                _MULTIPART_OVERHEAD_BYTES, max(4096, settings.agent_approval_max_bytes // 4)
            )
            raw_wire = await _read_body_bounded(
                request,
                max_bytes=settings.agent_approval_max_bytes + overhead,
                message=_TOO_LARGE_MSG,
            )
            form_request = _multipart_request_from_bytes(request, raw_wire)
            close_form_after = True
    else:
        pre_read_body = await _read_body_bounded(
            request, max_bytes=settings.agent_approval_max_bytes, message=_TOO_LARGE_MSG
        )

    body: bytes | None = None
    form: str | None = None
    files: list[AgentApprovalFile] = []
    used_bytes = 0
    try:
        if isinstance(route, APIRoute):
            await _refuse_what_would_be_refused(form_request, route, raw_body=pre_read_body)

        await enforce_pending_limits(db, company_id=key.company_id, key_id=key.id)

        if use_form:
            fields: dict[str, list[str]] = {}
            try:
                parsed_form = await form_request.form()
            except MultiPartException as exc:
                raise RequestValidationError(
                    [{"type": "multipart_invalid", "loc": ("body",), "msg": "Invalid multipart"}]
                ) from exc
            for name, value in parsed_form.multi_items():
                if isinstance(value, UploadFile):
                    if len(files) >= MAX_APPROVAL_FILES:
                        raise ApprovalTooLargeError(_TOO_LARGE_MSG)
                    await value.seek(0)
                    content = await read_upload_bounded(
                        value,
                        remaining=settings.agent_approval_max_bytes - used_bytes,
                        message=_TOO_LARGE_MSG,
                    )
                    await value.seek(0)
                    used_bytes += len(content)
                    files.append(
                        AgentApprovalFile(
                            field=name[:64],
                            attach=False,
                            filename=(value.filename or "fil")[:255],
                            content_type=(value.content_type or "application/octet-stream")[:255],
                            size=len(content),
                            content=content,
                        )
                    )
                else:
                    fields.setdefault(name, []).append(value)
            form = json.dumps(fields, ensure_ascii=False)
            used_bytes += len(form.encode())
        else:
            raw_bytes = pre_read_body or b""
            used_bytes = len(raw_bytes)
            body = raw_bytes or None
    finally:
        if close_form_after and isinstance(
            cached_form := getattr(form_request, "_form", None), FormData
        ):
            await cached_form.close()

    if used_bytes > settings.agent_approval_max_bytes:
        raise ApprovalTooLargeError(_TOO_LARGE_MSG)
    now = utc_now()
    company = await db.get(Company, key.company_id)
    effective_role = role
    if effective_role is None and company is not None:
        effective_role = await db.scalar(
            select(CompanyMembership.role).where(
                CompanyMembership.company_id == company.id,
                CompanyMembership.user_id == key.user_id,
            )
        )
    from myntos.auth import approval_fingerprints

    target_fingerprint = (
        await approval_fingerprints.compute_target_fingerprint(
            db,
            request.app,
            company,
            request.method,
            canonical_path,
            body=body,
            query=query_str,
            form=form,
            files=files,
            role=effective_role,
            user_id=key.user_id,
        )
        if company is not None and effective_role is not None
        else None
    )
    approval = AgentApproval(
        company_id=key.company_id,
        key_id=key.id,
        kind=AgentApprovalKind.REQUEST,
        status=AgentApprovalStatus.PENDING,
        scope=scope.value,
        label=label,
        is_psd2=is_psd2,
        is_mottak_mail=is_mottak_mail,
        note=read_note(request.headers.get(NOTE_HEADER)),
        method=request.method,
        path=canonical_path,
        query=query_str,
        content_type=content_type,
        body=body,
        form=form,
        target_fingerprint=target_fingerprint,
        created_at=now,
        expires_at=now + timedelta(days=settings.agent_approval_lifetime_days),
        files=files,
    )
    db.add(approval)
    await db.commit()
    from myntos.domain.notifications import service as notifications_service

    await notifications_service.dispatch_agent_approval_task(
        db, request, user_id=key.user_id, company_id=key.company_id, approval_id=approval.id
    )
    raise ApprovalHeld(approval)


# --- Reading ----------------------------------------------------------------------


def status_of(approval: AgentApproval, *, now: datetime) -> str:
    """The stored status, or what a pending one has become: ``expired``, ``key_stopped``.

    Derived on read, like a key's ``expired``. ``approval.key`` must be loaded.
    """
    if approval.status is AgentApprovalStatus.PENDING:
        key = approval.key
        # Only an agent key asks (an integration key never waits, rule 15), so
        # the key here always has its year.
        if key.revoked_at is not None or (
            key.expires_at is not None and as_utc(key.expires_at) <= now
        ):
            return "key_stopped"
        if as_utc(approval.expires_at) <= now:
            return "expired"
    return approval.status.value


def match_operation(app: ASGIApp, method: str, path: str) -> tuple[str, dict[str, Any]] | None:
    """Return ``(route_template, openapi_operation)`` for ``(method, path)``, or ``None``."""
    openapi = getattr(app, "openapi", None)
    if openapi is None:
        return None
    paths: dict[str, dict[str, Any]] = openapi()["paths"]
    verb = method.lower()
    for template in sorted(paths, key=lambda each: each.count("{")):
        literal = re.split(r"\{[^/{}]+\}", template)
        if (
            re.fullmatch("[^/]+".join(re.escape(part) for part in literal), path)
            and (operation := paths[template].get(verb)) is not None
        ):
            return template, operation
    return None


def operation_for(app: ASGIApp, method: str, path: str) -> dict[str, Any] | None:
    """The OpenAPI operation a stored request goes to, with everything it declares.

    Read from the published document rather than the router: FastAPI keeps
    included routers nested and lazily resolved, and the document is the
    public, flat statement of what each route is, extensions included. The
    template with the fewest parameters wins, so a literal segment
    (``…/innsending``) is preferred to a parameter (``…/{approval_id}``) as the
    router prefers it.
    """
    matched = match_operation(app, method, path)
    return matched[1] if matched is not None else None


async def list_approvals(
    db: AsyncSession,
    *,
    company_id: int,
    key_id: int | None = None,
    user_id: int | None = None,
    pending_only: bool = False,
    limit: int = 100,
    offset: int = 0,
) -> list[AgentApproval]:
    """The company's requests, newest first, narrowed to one key or one person's keys.

    A key sees what it asked itself. A person sees what their own keys asked,
    and somebody with ``member:manage`` everybody's, as with the keys
    themselves (:func:`myntos.auth.agent_keys.list_keys`).
    """
    bounded = max(1, min(limit, 500))
    safe_offset = max(0, offset)
    query = (
        select(AgentApproval)
        .join(AgentKey, AgentKey.id == AgentApproval.key_id)
        .where(AgentApproval.company_id == company_id)
        .options(
            selectinload(AgentApproval.key).selectinload(AgentKey.user),
            selectinload(AgentApproval.files),
        )
        .order_by(AgentApproval.created_at.desc(), AgentApproval.id.desc())
    )
    if key_id is not None:
        query = query.where(AgentApproval.key_id == key_id)
    if user_id is not None:
        query = query.where(AgentKey.user_id == user_id)
    if pending_only:
        now = utc_now()
        query = query.where(
            AgentApproval.status == AgentApprovalStatus.PENDING,
            AgentApproval.expires_at > now,
            AgentKey.revoked_at.is_(None),
            or_(AgentKey.expires_at.is_(None), AgentKey.expires_at > now),
        )
    return list(await db.scalars(query.offset(safe_offset).limit(bounded)))


async def get_approval(
    db: AsyncSession, *, company_id: int, approval_id: int, reload: bool = False
) -> AgentApproval:
    """One request, looked up with its company like every other sub-resource.

    ``reload`` reads the row again over what the session holds, for after a
    run, which wrote it from a statement the session never saw.
    """
    query = (
        select(AgentApproval)
        .where(AgentApproval.id == approval_id, AgentApproval.company_id == company_id)
        .options(
            selectinload(AgentApproval.key).selectinload(AgentKey.user),
            selectinload(AgentApproval.files),
        )
    )
    if reload:
        query = query.execution_options(populate_existing=True)
    approval = await db.scalar(query)
    if approval is None:
        raise ApprovalNotFoundError("fant ingen slik forespørsel")
    return approval


async def forget_files(db: AsyncSession, *, company_id: int) -> None:
    """Empty the stored files of every request in the company that no longer waits.

    Run, a file is in the bilag archive; declined, withdrawn, expired or left
    behind by a stopped key, there is nothing to keep it for. Done in one
    statement whenever the list is read, rather than in every place a key can
    stop, of which there are several and will be more.
    """
    now = utc_now()
    over = (
        select(AgentApproval.id)
        .join(AgentKey, AgentKey.id == AgentApproval.key_id)
        .where(
            AgentApproval.company_id == company_id,
            AgentApproval.status != AgentApprovalStatus.RUNNING,
            or_(
                AgentApproval.status != AgentApprovalStatus.PENDING,
                AgentApproval.expires_at <= now,
                AgentKey.revoked_at.is_not(None),
                AgentKey.expires_at <= now,
            ),
        )
    )
    await db.execute(
        update(AgentApprovalFile)
        .where(AgentApprovalFile.content.is_not(None), AgentApprovalFile.approval_id.in_(over))
        .values(content=None)
        .execution_options(synchronize_session=False)
    )


# --- Running ----------------------------------------------------------------------


@dataclass(frozen=True)
class _Answer:
    status: int
    content: bytes
    content_type: str | None

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def parsed(self) -> Any:
        lowered_ct = (self.content_type or "").lower()
        if "json" in lowered_ct:
            try:
                return json.loads(self.content)
            except (ValueError, UnicodeDecodeError, RecursionError):
                pass
        if "pdf" in lowered_ct or lowered_ct.startswith("image/") or "octet-stream" in lowered_ct:
            encoded = base64.b64encode(self.content).decode("ascii")
            if len(encoded) + 256 <= _RESULT_LENGTH:
                return {
                    "content_type": self.content_type,
                    "encoding": "base64",
                    "size": len(self.content),
                    "data": encoded,
                }
            return {
                "content_type": self.content_type,
                "size": len(self.content),
                "truncated": True,
            }
        return self.content[:_RESULT_LENGTH].decode("utf-8", errors="replace") or None


async def _send(
    app: ASGIApp,
    replay: Replay,
    *,
    method: str,
    path: str,
    query: str = "",
    content: bytes | None = None,
    content_type: str | None = None,
    fields: dict[str, list[str]] | None = None,
    files: list[tuple[str, tuple[str, bytes, str]]] | None = None,
) -> _Answer:
    """Send one request through the whole application, as the approved key.

    Through httpx's ASGI transport rather than a scope built by hand, because
    the transport already speaks every part of ASGI a request can touch (the
    body, a disconnect, background tasks after the response), and the one
    thing it cannot do, add a key to the scope, is a three-line wrapper.
    """

    if not path.startswith("/") or path.startswith("//"):
        raise ValueError("approval replay path must be a single-slash origin-form path")
    raw_query = query.encode("latin-1")

    async def as_approved(scope: Scope, receive: Receive, send: Send) -> None:
        # Preserve exact held path & query_string so URL parsing (e.g. '#' in query) matches hold.
        await app(
            {**scope, "path": path, "query_string": raw_query, REPLAY_SCOPE: replay}, receive, send
        )

    # Raise only if something escapes UnhandledErrorMiddleware (e.g. post-header
    # commit/BackgroundTasks or outer middleware), so approvals.run logs it rather
    # than absorbing it silently into an unlogged 500.
    transport = httpx.ASGITransport(app=as_approved, raise_app_exceptions=True)
    encoded_path = quote(path, safe="/:@!$&'()*+,;=-._~")
    encoded_query = quote(query, safe="=&+%:@!$'()*,;/-._~?/") if query else ""
    target = encoded_path + (f"?{encoded_query}" if encoded_query else "")
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://myntos.internal",
        trust_env=False,
        follow_redirects=False,
    ) as client:
        if files or fields is not None:
            response = await client.request(method, target, data=fields or {}, files=files or None)
        else:
            headers = {"content-type": content_type} if content_type else {}
            req_kwargs: dict[str, Any] = {"headers": headers}
            if content is not None or content_type:
                req_kwargs["content"] = content or b""
            response = await client.request(method, target, **req_kwargs)
    return _Answer(response.status_code, response.content, response.headers.get("content-type"))


@dataclass(frozen=True)
class Claimed:
    """What a claimed request needs to run, copied out before the claim is committed.

    Copied, because after the commit nothing may read the row again until the
    run is over: on SQLite a read in the outer session can hold the lock the
    replayed request needs to write.
    """

    replay: Replay
    company_id: int
    method: str
    path: str
    query: str
    content_type: str | None
    body: bytes | None
    form: dict[str, list[str]] | None
    form_files: list[tuple[str, tuple[str, bytes, str]]]
    attachments: list[tuple[str, bytes, str]]
    attachments_route: str | None

    @classmethod
    def of(
        cls,
        approval: AgentApproval,
        attachments_route: str | None,
        *,
        route_template: str | None = None,
    ) -> Claimed:
        return cls(
            replay=Replay(
                approval_id=approval.id,
                key_id=approval.key_id,
                company_id=approval.company_id,
                method=approval.method.upper(),
                path=approval.path,
                route_template=route_template,
                scope=approval.scope or None,
                is_psd2=bool(approval.is_psd2),
                is_mottak_mail=bool(approval.is_mottak_mail),
            ),
            company_id=approval.company_id,
            method=approval.method,
            path=approval.path,
            query=approval.query,
            content_type=approval.content_type,
            body=approval.body,
            form=json.loads(approval.form) if approval.form is not None else None,
            form_files=[
                (item.field, (item.filename, item.content or b"", item.content_type))
                for item in approval.files
                if not item.attach
            ],
            attachments=[
                (item.filename, item.content or b"", item.content_type)
                for item in approval.files
                if item.attach
            ],
            attachments_route=attachments_route,
        )


@dataclass(frozen=True)
class Outcome:
    ok: bool
    status: int
    result: str


async def run(app: ASGIApp, claimed: Claimed) -> Outcome:
    """Send a claimed request, then its attachments to the voucher it made.

    An attachment that fails does not fail the request: the payment is posted
    by then and a posted voucher is history, so the outcome says which file
    did not reach the archive, for the person to add by hand.
    """
    try:
        answer = await _send(
            app,
            claimed.replay,
            method=claimed.method,
            path=claimed.path,
            query=claimed.query,
            content=claimed.body,
            content_type=claimed.content_type,
            fields=claimed.form,
            files=claimed.form_files or None,
        )
    except Exception:  # the row must not be left saying it is still running
        logger.exception("approved request %s could not be sent", claimed.replay.approval_id)
        return Outcome(ok=False, status=500, result=json.dumps({"body": None}))

    parsed = answer.parsed()
    attached: list[dict[str, Any]] = []
    raw_target = parsed.get("id") if isinstance(parsed, dict) else None
    if raw_target is None and isinstance(parsed, dict):
        raw_target = parsed.get("voucher_id")
    target: int | None = None
    if isinstance(raw_target, int) and not isinstance(raw_target, bool) and raw_target > 0:
        target = raw_target
    elif isinstance(raw_target, str) and _is_canonical_unsigned_int_segment(raw_target):
        target = int(raw_target) or None
    if answer.ok and claimed.attachments and claimed.attachments_route and target is not None:
        path = claimed.attachments_route.format(company_id=claimed.company_id, id=target)
        attach_match = match_operation(app, "POST", path)
        attach_template = attach_match[0] if attach_match is not None else None
        raw_attach_scope = attach_match[1].get("x-myntos-key-scope") if attach_match else None
        attach_replay = Replay(
            approval_id=claimed.replay.approval_id,
            key_id=claimed.replay.key_id,
            company_id=claimed.company_id,
            method="POST",
            path=path,
            route_template=attach_template,
            scope=raw_attach_scope if isinstance(raw_attach_scope, str) else None,
        )
        for filename, content, content_type in claimed.attachments:
            try:
                sent = await _send(
                    app,
                    attach_replay,
                    method="POST",
                    path=path,
                    fields={"filename": [filename]},
                    files=[("file", (filename, content, content_type))],
                )
            except Exception:
                logger.exception(
                    "approved request %s attachment could not be sent", claimed.replay.approval_id
                )
                attached.append({"filename": filename, "status": 500, "body": None})
                continue
            attached.append({"filename": filename, "status": sent.status, "body": sent.parsed()})
    elif answer.ok and claimed.attachments and claimed.attachments_route and target is None:
        logger.warning(
            "approved request %s succeeded without voucher id; %d attachment(s) unlinked",
            claimed.replay.approval_id,
            len(claimed.attachments),
        )
        attached.extend(
            {"filename": filename, "status": 500, "body": {"code": "attachment_target_missing"}}
            for filename, _, _ in claimed.attachments
        )

    result = json.dumps({"body": parsed, "attachments": attached}, ensure_ascii=False, default=str)
    if len(result) > _RESULT_LENGTH:
        result = json.dumps({"body": None, "attachments": attached, "truncated": True})
    return Outcome(ok=answer.ok, status=answer.status, result=result)

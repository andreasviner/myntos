"""Mottatt direct document upload Remote MCP tool executor (``upload_to_mottak``)."""

from __future__ import annotations

import base64
import binascii
import hashlib
import logging
from collections.abc import Callable
from typing import Any, Protocol

from fastapi import BackgroundTasks, Request
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.agent_keys import KeyAccess
from myntos.core.config import get_settings
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.errors import InvalidIdempotencyKeyError
from myntos.domain.identity.models import AgentKeyScope, CompanyMembership
from myntos.domain.ledger.models import Company
from myntos.domain.mottak import auto_ki as mottak_auto_ki
from myntos.domain.mottak import service as mottak_service
from myntos.domain.webhooks import service as webhook_service
from myntos.storage import get_storage
from myntos.storage.base import DocumentStorage

from .mcp_idempotency import run_idempotent_mcp_tool, validate_mcp_idempotency_key
from .mcp_widgets import tool_meta_for_widget, widget_uri_for_tool

# Bound total decoded bytes per single JSON-RPC call so concurrent MCP uploads
# stay well within production RAM limits (callers with larger batches can split
# into multiple upload_to_mottak calls or use multipart POST .../mottak/last-opp).
MAX_MCP_UPLOAD_TOTAL_BYTES = MAX_ATTACHMENT_BYTES
_MAX_SINGLE_BASE64_CHARS = ((MAX_ATTACHMENT_BYTES + 2) // 3) * 4 + 256


class _OkFn(Protocol):
    def __call__(
        self, payload: dict[str, Any], *, meta: dict[str, Any] | None = None
    ) -> dict[str, Any]: ...


def _decode_base64_payload(raw_value: Any, *, filename: str) -> bytes:
    """Decode raw base64 or a ``data:<mime>;base64,<payload>`` URI safely."""
    if not isinstance(raw_value, str):
        raise ValueError(f"content_base64 for {filename!r} må være en tekststreng")
    stripped = raw_value.strip()
    if not stripped:
        raise ValueError(f"content_base64 for {filename!r} kan ikke være tom")

    if stripped.lower().startswith("data:"):
        header, sep, payload = stripped.partition(",")
        if not sep or ";base64" not in header.lower():
            raise ValueError(
                f"data-URI for {filename!r} må være base64-kodet (data:<type>;base64,...)"
            )
        encoded = payload
    else:
        encoded = stripped

    compact = "".join(encoded.split())
    if not compact:
        raise ValueError(f"content_base64 for {filename!r} inneholder ingen fildata")
    if len(compact) > _MAX_SINGLE_BASE64_CHARS:
        raise ValueError(
            f"filen {filename!r} er for stor (maks {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MB)"
        )
    try:
        decoded = base64.b64decode(compact, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"ugyldig base64-koding for {filename!r}") from exc
    if not decoded:
        raise ValueError(f"filen {filename!r} er tom")
    if len(decoded) > MAX_ATTACHMENT_BYTES:
        raise ValueError(
            f"filen {filename!r} er for stor (maks {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MB)"
        )
    return decoded


def _parse_upload_files(raw_files: Any) -> list[tuple[str, bytes, str]]:
    """Validate and decode ``files`` into ``(filename, raw_bytes, sha256_hex)`` tuples."""
    if not isinstance(raw_files, list) or not raw_files:
        raise ValueError("files må inneholde mellom 1 og 10 filer")
    if len(raw_files) > mottak_service.MAX_DIRECT_UPLOAD_FILES:
        raise ValueError(
            f"du kan laste opp høyst {mottak_service.MAX_DIRECT_UPLOAD_FILES} filer samtidig "
            "til Innboks"
        )

    decoded_files: list[tuple[str, bytes, str]] = []
    total_bytes = 0
    for idx, entry in enumerate(raw_files, start=1):
        if not isinstance(entry, dict):
            raise ValueError(f"fil #{idx} må være et objekt med filename og content_base64")
        raw_name = entry.get("filename")
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise ValueError(f"filename mangler for fil #{idx}")
        if "\x00" in raw_name:
            raise ValueError(f"filename for fil #{idx} inneholder ugyldige tegn")
        filename = raw_name.strip()[:255]
        content = _decode_base64_payload(entry.get("content_base64"), filename=filename)
        total_bytes += len(content)
        if total_bytes > MAX_MCP_UPLOAD_TOTAL_BYTES:
            raise ValueError(
                f"samlet filstørrelse overstiger {MAX_MCP_UPLOAD_TOTAL_BYTES // (1024 * 1024)} MB "
                "i ett MCP-kall. Del opp filene på flere kall."
            )
        digest = hashlib.sha256(content).hexdigest()
        decoded_files.append((filename, content, digest))
    return decoded_files


async def call_mottak_mcp_tool(
    db: AsyncSession,
    *,
    access: KeyAccess,
    company: Company,
    membership: CompanyMembership,
    tool_name: str,
    arguments: dict[str, Any],
    ok_fn: _OkFn,
    err_fn: Callable[[str, str], dict[str, Any]],
    storage: DocumentStorage | None = None,
    request: Request | None = None,
    background: BackgroundTasks | None = None,
) -> dict[str, Any] | None:
    """Execute ``upload_to_mottak``, or return ``None`` if not handled here."""
    if tool_name != "upload_to_mottak":
        return None

    key = access.key
    if not has_permission(membership.role, Permission.LEDGER_WRITE):
        return err_fn("rollen din mangler ledger:write-tilgang", "permission_denied")
    if AgentKeyScope.WRITE not in key.scope_set:
        if AgentKeyScope.WRITE in key.approval_scope_set:
            return err_fn(
                "denne nøkkelen krever menneskelig godkjenning for «write». "
                f"Kall POST /api/v1/companies/{company.id}/mottak/last-opp direkte slik at "
                "opplastingen havner i godkjenningskøen på /godkjenning/.",
                "approval_required",
            )
        return err_fn(
            "nøkkelen mangler tilgangen «write» for å laste opp bilag til Innboks",
            "missing_scope",
        )

    raw_idempotency_key = arguments.get("idempotency_key")
    try:
        validate_mcp_idempotency_key(raw_idempotency_key)
    except InvalidIdempotencyKeyError as exc:
        return err_fn(str(exc), "invalid_idempotency_key")

    try:
        parsed_files = _parse_upload_files(arguments.get("files"))
    except ValueError as exc:
        return err_fn(str(exc), "invalid_params")

    raw_note = arguments.get("note")
    if raw_note is not None and not isinstance(raw_note, str):
        return err_fn("note må være en tekststreng", "invalid_params")
    if isinstance(raw_note, str) and "\x00" in raw_note:
        return err_fn("note inneholder ugyldige tegn", "invalid_params")
    cleaned_note = (
        raw_note.strip()[:255] if isinstance(raw_note, str) and raw_note.strip() else None
    )

    active_storage = storage if storage is not None else get_storage()
    settings = get_settings()
    company_id = company.id
    is_test_company = bool(getattr(company, "is_test", False))
    user_id = access.user.id
    uploader_email = access.user.email
    uploader_name = access.user.full_name
    canonical_request = {
        "note": cleaned_note,
        "files": [
            {"filename": name, "sha256": digest, "byte_size": len(raw)}
            for name, raw, digest in parsed_files
        ],
    }
    uri = widget_uri_for_tool("upload_to_mottak")
    created_doc_ids: list[int] = []
    uploaded_keys: list[str] = []

    async def _upload_payload() -> dict[str, Any]:
        created_doc_ids.clear()
        uploaded_keys.clear()
        docs = await mottak_service.upload_mail_documents(
            db,
            active_storage,
            company=company,
            files=[(name, raw) for name, raw, _ in parsed_files],
            uploader_email=uploader_email,
            uploader_name=uploader_name,
            domain=settings.inbound_email_domain,
            note=cleaned_note,
            uploaded_keys=uploaded_keys,
        )
        created_doc_ids.extend(doc.id for doc in docs)
        return {
            "company_id": company_id,
            "uploaded_count": len(docs),
            "source_kind": "opplasting",
            "sender_trust": "egen_opplasting",
            "documents": [
                {
                    "id": doc.id,
                    "filename": doc.filename,
                    "content_type": doc.content_type,
                    "byte_size": doc.byte_size,
                    "subject": doc.subject,
                    "status": doc.status.value,
                    "source_kind": doc.source_kind,
                    "sender_trust": "egen_opplasting",
                    "received_at": doc.received_at.isoformat(),
                    "hint_gross_amount": (
                        str(doc.hint_gross_amount) if doc.hint_gross_amount is not None else None
                    ),
                    "hint_date": doc.hint_date.isoformat() if doc.hint_date is not None else None,
                    "hint_vendor": doc.hint_vendor,
                    "hint_invoice_number": doc.hint_invoice_number,
                    "hint_kid": doc.hint_kid,
                    "possible_duplicate_reason": doc.possible_duplicate_reason,
                    "possible_duplicate_of_mail_id": doc.possible_duplicate_of_mail_id,
                    "possible_duplicate_of_voucher_id": doc.possible_duplicate_of_voucher_id,
                }
                for doc in docs
            ],
        }

    async def _cleanup_uncommitted_blobs() -> None:
        created_doc_ids.clear()
        if not uploaded_keys:
            return
        keys_to_delete = list(uploaded_keys)
        uploaded_keys.clear()
        _log = logging.getLogger(__name__)
        if db.in_transaction() and not db.in_nested_transaction():
            try:
                await db.rollback()
            except Exception:
                _log.warning(
                    "Could not roll back DB before deleting uncommitted MCP blobs",
                    exc_info=True,
                )
        for key in keys_to_delete:
            try:
                await active_storage.delete(key)
            except Exception:
                _log.warning("Could not delete uncommitted MCP blob %s", key, exc_info=True)

    result = await run_idempotent_mcp_tool(
        db,
        company_id=company_id,
        user_id=user_id,
        tool_name="upload_to_mottak",
        raw_idempotency_key=raw_idempotency_key,
        canonical_request=canonical_request,
        execute=_upload_payload,
        ok_fn=ok_fn,
        err_fn=err_fn,
        meta=tool_meta_for_widget(uri) if uri else None,
        refresh_objects=(company, access.user),
        commit_claim_before_execute=True,
        on_rollback=_cleanup_uncommitted_blobs,
    )
    uploaded_keys.clear()

    structured = result.get("structuredContent")
    replayed = isinstance(structured, dict) and bool(structured.get("idempotency_replayed"))
    if (
        created_doc_ids
        and not result.get("isError")
        and not replayed
        and request is not None
        and background is not None
    ):
        for doc_id in created_doc_ids:
            await webhook_service.schedule_event(
                db,
                request,
                background,
                company_id=company_id,
                event_type="innkommende.mottatt",
                resource_type="incoming_document",
                resource_id=doc_id,
            )
        if not is_test_company:
            await mottak_auto_ki.schedule_mottak_auto_analysis(
                db,
                request,
                background,
                company_id=company_id,
                mail_ids=created_doc_ids,
            )

    return result

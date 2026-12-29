"""PDF attachment (skattemelding-vedlegg) routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, Path, Response, UploadFile, status
from sqlalchemy import select

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_write,
)
from myntos.api.files import read_upload_capped
from myntos.api.v1._altinn_inflight import (
    delete_orphan_blobs,
    rollback_and_delete_orphan_blobs,
    run_uninterruptible,
)
from myntos.db.session import release_db_before_io
from myntos.domain.bilag.errors import AttachmentNotFoundError
from myntos.domain.bilag.models import Attachment
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.models import Company
from myntos.integrations.altinn.attachments import (
    SKATTEMELDING_ATTACHMENT_RULES,
    AltinnAttachmentError,
    deduplicate_filenames,
    validate_and_prepare_attachments,
)
from myntos.skattemelding import service
from myntos.skattemelding.errors import SkattemeldingAttachmentInvalidError

from .auth_guards import is_valid_pg_int32, lock_company_for_skattemelding_write
from .helpers import _attachment_response
from .schemas import SkattemeldingAttachmentListResponse, SkattemeldingAttachmentResponse

router = APIRouter(tags=["skattemelding"])

_YearPath = Annotated[int, Path(ge=2000, le=2100)]


@router.get(
    "/companies/{company_id}/skattemelding/{year}/vedlegg",
    openapi_extra=KEY_READ,
)
async def list_skattemelding_attachments(
    year: _YearPath,
    context: CurrentCompany,
    db: DbSession,
) -> SkattemeldingAttachmentListResponse:
    """List PDF attachments queued for a company's tax return year (skattemelding-vedlegg).

    Every PDF listed here is uploaded to Altinn under data type
    ``skattemelding-vedlegg`` when the checked skattemelding is submitted.

    Refusals: 422 ``skattemelding_year_not_supported``. Needs ``ledger:read``;
    a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    service.require_supported(year, company=context.company)
    rows = await service.list_attachments(db, company=context.company, year=year)
    return SkattemeldingAttachmentListResponse(
        company_id=context.company.id,
        year=year,
        attachments=[_attachment_response(r) for r in rows],
    )


@router.post(
    "/companies/{company_id}/skattemelding/{year}/vedlegg",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("legge ved et PDF-vedlegg til skattemeldingen"),
)
async def add_skattemelding_attachment(
    year: _YearPath,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    file: Annotated[UploadFile | None, File()] = None,
    bilag_attachment_id: Annotated[int | None, Form()] = None,
) -> SkattemeldingAttachmentResponse:
    """Attach a PDF document to a company's tax return year (skattemelding-vedlegg).

    Provide either a multipart PDF ``file`` upload or ``bilag_attachment_id``
    pointing to an existing PDF bilag attachment belonging to this company.
    Enforces Altinn 3 attachment rules (PDF only, valid ``%PDF-`` magic bytes,
    max 25 MB per file, max 50 attachments per submission, unique sanitized
    filenames).

    Refusals: 404 ``attachment_not_found``; 422
    ``skattemelding_attachment_invalid`` or ``skattemelding_year_not_supported``.
    Needs ``ledger:write``; a key needs ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    service.require_supported(year, company=context.company)
    company = context.company
    if (file is None) == (bilag_attachment_id is None):
        raise SkattemeldingAttachmentInvalidError(
            "oppgi enten en PDF-fil (file) eller en eksisterende bilag_attachment_id, ikke begge"
        )

    raw_filename: str
    content: bytes
    content_type: str
    linked_bilag_id: int | None = None

    if bilag_attachment_id is not None:
        if not is_valid_pg_int32(bilag_attachment_id):
            raise AttachmentNotFoundError("finner ikke bilaget i selskapet")
        bilag_row = await db.scalar(
            select(Attachment).where(
                Attachment.id == bilag_attachment_id,
                Attachment.company_id == company.id,
                Attachment.removed_at.is_(None),
            )
        )
        if bilag_row is None:
            raise AttachmentNotFoundError("finner ikke bilaget i selskapet")
        if bilag_row.byte_size > SKATTEMELDING_ATTACHMENT_RULES.max_bytes_per_file:
            raise SkattemeldingAttachmentInvalidError(
                f"'{bilag_row.filename}' is {bilag_row.byte_size} bytes; Altinn's limit is "
                f"{SKATTEMELDING_ATTACHMENT_RULES.max_bytes_per_file}"
            )
        bilag_storage_key = bilag_row.storage_key
        raw_filename = bilag_row.filename
        content_type = bilag_row.content_type
        linked_bilag_id = bilag_row.id
        await release_db_before_io(db)
        content = await storage.load(bilag_storage_key)
    elif file is not None:
        limit = SKATTEMELDING_ATTACHMENT_RULES.max_bytes_per_file
        content = await read_upload_capped(file, max_bytes=limit)
        raw_filename = file.filename or "vedlegg.pdf"
        content_type = file.content_type or "application/pdf"

    if not content.startswith(b"%PDF-"):
        raise SkattemeldingAttachmentInvalidError("skattemelding-vedlegg må være en gyldig PDF-fil")

    existing = await service.list_attachments(db, company=company, year=year)
    if len(existing) >= SKATTEMELDING_ATTACHMENT_RULES.max_count:
        raise SkattemeldingAttachmentInvalidError(
            f"skattemeldingen kan ha høyst {SKATTEMELDING_ATTACHMENT_RULES.max_count} vedlegg"
        )
    try:
        prepared_files = validate_and_prepare_attachments(
            [(raw_filename, content, content_type)],
            rules=SKATTEMELDING_ATTACHMENT_RULES,
            deduplicate=True,
        )
    except AltinnAttachmentError as error:
        raise SkattemeldingAttachmentInvalidError(str(error)) from None

    prepared_file = prepared_files[0]
    unique_names = deduplicate_filenames(
        [*[a.filename for a in existing], prepared_file.filename],
        reserved=SKATTEMELDING_ATTACHMENT_RULES.reserved_filenames,
    )
    final_name = unique_names[-1]

    company_id = company.id
    membership_id = context.membership.id
    user_id = user.id
    session_id = context.session.id if context.session is not None else None
    agent_key_id = context.agent_key.id if context.agent_key is not None else None

    await release_db_before_io(db)
    storage_key = await storage.save(
        content=prepared_file.content,
        filename=final_name,
        content_type=prepared_file.content_type,
    )
    committed = False

    async def _commit_attachment() -> SkattemeldingAttachmentResponse:
        nonlocal committed
        # Serialize concurrent uploads under canonical User -> Company FOR NO KEY UPDATE
        # and re-verify live auth/membership/2FA/open-company after storage I/O.
        fresh_company, _, fresh_user = await lock_company_for_skattemelding_write(
            db,
            company_id=company_id,
            membership_id=membership_id,
            user_id=user_id,
            session_id=session_id,
            agent_key_id=agent_key_id,
            feature="Vedlegg til skattemelding",
            require_non_test=False,
        )
        if linked_bilag_id is not None:
            live_bilag_id = await db.scalar(
                select(Attachment.id)
                .where(
                    Attachment.id == linked_bilag_id,
                    Attachment.company_id == fresh_company.id,
                    Attachment.removed_at.is_(None),
                )
                .with_for_update(key_share=True)
            )
            if live_bilag_id is None:
                raise AttachmentNotFoundError("finner ikke bilaget i selskapet")
        locked_existing = await service.list_attachments(db, company=fresh_company, year=year)
        if len(locked_existing) >= SKATTEMELDING_ATTACHMENT_RULES.max_count:
            raise SkattemeldingAttachmentInvalidError(
                f"skattemeldingen kan ha høyst {SKATTEMELDING_ATTACHMENT_RULES.max_count} vedlegg"
            )
        deduped_name = deduplicate_filenames(
            [*[a.filename for a in locked_existing], prepared_file.filename],
            reserved=SKATTEMELDING_ATTACHMENT_RULES.reserved_filenames,
        )[-1]
        row = await service.create_attachment(
            db,
            company=fresh_company,
            year=year,
            filename=deduped_name,
            content_type=prepared_file.content_type,
            content=prepared_file.content,
            storage_key=storage_key,
            user_id=fresh_user.id,
            bilag_attachment_id=linked_bilag_id,
        )
        response = _attachment_response(row)
        await db.commit()
        committed = True
        return response

    try:
        return await run_uninterruptible(_commit_attachment())
    except BaseException:
        if not committed:
            await rollback_and_delete_orphan_blobs(
                db, storage, [storage_key], context="skattemelding attachment"
            )
        raise


@router.delete(
    "/companies/{company_id}/skattemelding/{year}/vedlegg/{attachment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("fjerne et vedlegg fra skattemeldingen"),
)
async def delete_skattemelding_attachment(
    year: _YearPath,
    attachment_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
) -> Response:
    """Remove a queued PDF attachment from a company's tax return year.

    Deletes both the database record and the stored PDF copy (leaving any
    linked original bilag untouched).

    Refusals: 404 ``skattemelding_attachment_not_found``. Needs
    ``ledger:write``; a key needs ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await db.execute(
        select(Company.id).where(Company.id == context.company.id).with_for_update(key_share=True)
    )
    deleted = await service.delete_attachment(
        db, company=context.company, year=year, attachment_id=attachment_id
    )
    deleted_key = deleted.storage_key
    # Commit DB deletion BEFORE deleting from R2 so a commit failure never
    # leaves a live DB row pointing at an already-deleted PDF blob.
    await db.commit()
    await delete_orphan_blobs(storage, [deleted_key], context="skattemelding attachment delete")
    return Response(status_code=status.HTTP_204_NO_CONTENT)

"""MVA-melding pre-upload feedback storage, failure response, and in-flight guard helpers."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from fastapi import status
from fastapi.responses import JSONResponse

from myntos.api.deps import DbSession, Storage
from myntos.api.errors import localized_error_detail
from myntos.api.v1._altinn_inflight import (
    STALE_PENDING_ERROR_NB,
    UNSUBMITTED_INSTANCE_ERROR_NB,
    delete_orphan_blobs,
    is_stale_pending_instance_marker,
    rollback_and_delete_orphan_blobs,
    run_uninterruptible,
)
from myntos.api.v1.mva_schemas import FilingResponse
from myntos.core.clock import utc_now
from myntos.domain.mva import melding as melding_module
from myntos.domain.mva import service
from myntos.domain.mva.errors import FilingNotSubmittableError
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.integrations.skatteetaten import mva as mva_integration

from .mva_helpers import _filing_response, logger

# Data types produced only after Altinn accepts the submission. A bare
# ``valideringsresultat`` can exist on an unended instance whose ``process/next``
# validation failed, so it must never alone promote a failed/unsubmitted row to
# ``sendt`` or trigger a 2740 settlement posting.
_SUBMISSION_PROOF_DATA_TYPES: frozenset[str] = frozenset({"kvittering", "betalingsinformasjon"})


@dataclass(frozen=True)
class UploadedFeedbackDoc:
    data_type: str
    filename: str
    content_type: str
    content: bytes
    storage_key: str


async def upload_feedback_blobs(
    storage: Storage,
    feedback: mva_integration.MvaFeedback,
    *,
    skip_types: set[str],
) -> list[UploadedFeedbackDoc]:
    """Upload new feedback documents to object storage BEFORE acquiring DB locks."""
    uploaded: list[UploadedFeedbackDoc] = []
    try:
        for data_type, content in feedback.documents.items():
            if data_type in skip_types:
                continue
            element = feedback.instance.element_of_type(data_type)
            content_type = (element.content_type if element else None) or (
                "application/pdf" if data_type == "kvittering" else "application/xml"
            )
            media = content_type.split(";")[0].strip()
            extension = "pdf" if media == "application/pdf" else "xml"
            filename = (element.filename if element else None) or f"{data_type}.{extension}"
            key = await storage.save(content=content, filename=filename, content_type=media)
            uploaded.append(
                UploadedFeedbackDoc(
                    data_type=data_type,
                    filename=filename,
                    content_type=media,
                    content=content,
                    storage_key=key,
                )
            )
    except BaseException:
        await delete_orphan_blobs(
            storage,
            (doc.storage_key for doc in uploaded),
            context="MVA feedback partial upload",
        )
        raise
    return uploaded


async def record_feedback_documents(
    db: DbSession,
    filing: MvaFiling,
    feedback: mva_integration.MvaFeedback,
    uploaded: list[UploadedFeedbackDoc],
) -> list[str]:
    """Attach pre-uploaded feedback blobs under lock; return orphaned duplicate keys."""
    have = {document.data_type for document in filing.documents}
    orphan_keys: list[str] = []
    for doc in uploaded:
        if doc.data_type in have:
            orphan_keys.append(doc.storage_key)
            continue
        await service.record_document(
            db,
            filing,
            data_type=doc.data_type,
            filename=doc.filename,
            content_type=doc.content_type,
            content=doc.content,
            storage_key=doc.storage_key,
        )
        have.add(doc.data_type)
        if doc.data_type == "betalingsinformasjon":
            try:
                service.record_payment(filing, melding_module.parse_payment(doc.content))
            except melding_module.MeldingError:
                logger.exception("betalingsinformasjon for filing %s was unreadable", filing.id)
    if feedback.is_complete and filing.feedback_received_at is None:
        filing.feedback_received_at = utc_now()
        filing.status = FilingStatus.MOTTATT.value
    await db.flush()
    return orphan_keys


async def persist_polled_feedback(
    db: DbSession,
    storage: Storage,
    *,
    filing_id: int,
    user_id: int,
    filer_name_fallback: str | None,
    feedback: mva_integration.MvaFeedback,
    uploaded_feedback: list[UploadedFeedbackDoc],
    lock_filing: Callable[[], Awaitable[MvaFiling]],
    record_docs: Callable[
        [DbSession, MvaFiling, mva_integration.MvaFeedback, list[UploadedFeedbackDoc]],
        Awaitable[list[str]],
    ] = record_feedback_documents,
) -> tuple[FilingResponse | None, bool]:
    """Persist polled MVA feedback under a shielded commit; clean uncommitted/duplicate blobs."""
    committed = False
    early_response: FilingResponse | None = None
    was_filed = False
    orphan_keys: list[str] = []

    async def _commit_polled() -> None:
        nonlocal committed, early_response, was_filed
        filing = await lock_filing()
        if filing.status == FilingStatus.MOTTATT.value:
            early_response = _filing_response(filing)
            await db.rollback()
            orphan_keys.extend(doc.storage_key for doc in uploaded_feedback)
            committed = True
            return
        was_filed = FilingStatus(filing.status).is_filed
        has_submission_proof = feedback.instance.process_ended or any(
            dt in feedback.documents for dt in _SUBMISSION_PROOF_DATA_TYPES
        )
        if not was_filed:
            if not has_submission_proof:
                was_validert = filing.status == FilingStatus.VALIDERT.value
                if was_validert:
                    filing.status = FilingStatus.FEILET.value
                    filing.error = (filing.error or UNSUBMITTED_INSTANCE_ERROR_NB)[:1000]
                early_response = _filing_response(filing)
                await (db.commit() if was_validert else db.rollback())
                orphan_keys.extend(doc.storage_key for doc in uploaded_feedback)
                committed = True
                return
            filing.status = FilingStatus.SENDT.value
            filing.submitted_at = filing.submitted_at or utc_now()
            filing.submitted_by_user_id = filing.submitted_by_user_id or user_id
            filing.submitted_by_name = filing.submitted_by_name or filer_name_fallback
            filing.error = None

        orphan_keys.extend(await record_docs(db, filing, feedback, uploaded_feedback))
        await db.commit()
        committed = True

    try:
        await run_uninterruptible(_commit_polled())
    except BaseException:
        if not committed:
            await rollback_and_delete_orphan_blobs(
                db,
                storage,
                [doc.storage_key for doc in uploaded_feedback],
                context=f"mva feedback {filing_id} failure",
            )
        raise
    finally:
        if committed and orphan_keys:
            await delete_orphan_blobs(
                storage, orphan_keys, context=f"mva feedback {filing_id} duplicate"
            )
    return early_response, was_filed


def failed_mva_response(filing: MvaFiling, message: str) -> JSONResponse:
    """A 502 that keeps the row: see ``mva_filing`` docstring."""
    filing.status = FilingStatus.FEILET.value
    filing.error = message[:1000]
    detail = (
        "Ingenting ble sendt: Altinn fikk ikke opprettet innsendingen. "
        "Kontroller meldingen på nytt og send igjen."
        if filing.altinn_instance_id is None
        else "Innsendingen stoppet underveis. Ingenting er bekreftet sendt. "
        "Se i innboksen til selskapet på altinn.no før du prøver igjen, "
        "og kontroller meldingen på nytt."
    )
    return JSONResponse(
        status_code=status.HTTP_502_BAD_GATEWAY,
        content={
            "detail": localized_error_detail("submission_failed", detail),
            "code": "submission_failed",
            "filing": _filing_response(filing).model_dump(mode="json"),
        },
    )


def refuse_if_inflight_mva_submission(
    filings: list[MvaFiling],
    *,
    exclude_filing_id: int | None = None,
    recover: bool = False,
) -> None:
    """Stop a second concurrent send while another filing holds a live Altinn instance.

    Stale ``pending:<epoch>`` reservations older than the recovery TTL are
    ignored during unlocked pre-checks and transitioned to ``feilet`` when
    ``recover=True`` under ``Company FOR UPDATE``.
    """
    for existing in filings:
        if exclude_filing_id is not None and existing.id == exclude_filing_id:
            continue
        if existing.status != FilingStatus.VALIDERT.value or existing.altinn_instance_id is None:
            continue
        if is_stale_pending_instance_marker(
            existing.altinn_instance_id, fallback_started_at=existing.validated_at
        ):
            if recover:
                existing.altinn_instance_id = None
                existing.status = FilingStatus.FEILET.value
                existing.error = STALE_PENDING_ERROR_NB
            continue
        raise FilingNotSubmittableError(
            "det pågår allerede en innsending av mva-melding for denne terminen; "
            "kontroller status i Altinn før du prøver igjen"
        )

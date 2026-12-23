"""Skattemelding PDF attachments and asynchronous validation job persistence."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.ledger.models import Company
from myntos.skattemelding import personlig, upersonlig
from myntos.skattemelding.envelope import FetchedMelding, Validering
from myntos.skattemelding.errors import (
    SkattemeldingAttachmentNotFoundError,
    SkattemeldingValidationJobNotFoundError,
)
from myntos.skattemelding.models import (
    SkattemeldingAttachment,
    SkattemeldingFiling,
    SkattemeldingStatus,
    SkattemeldingValidationJob,
)

if TYPE_CHECKING:
    from myntos.skattemelding.service import Prepared


# --- User PDF attachments (skattemelding-vedlegg) ---------------------------------


async def list_attachments(
    db: AsyncSession, *, company: Company, year: int
) -> list[SkattemeldingAttachment]:
    return list(
        await db.scalars(
            select(SkattemeldingAttachment)
            .where(
                SkattemeldingAttachment.company_id == company.id,
                SkattemeldingAttachment.year == year,
            )
            .order_by(SkattemeldingAttachment.id)
        )
    )


async def get_attachment(
    db: AsyncSession, *, company: Company, year: int, attachment_id: int
) -> SkattemeldingAttachment:
    row = await db.scalar(
        select(SkattemeldingAttachment).where(
            SkattemeldingAttachment.id == attachment_id,
            SkattemeldingAttachment.company_id == company.id,
            SkattemeldingAttachment.year == year,
        )
    )
    if row is None:
        raise SkattemeldingAttachmentNotFoundError("finner ikke vedlegget til skattemeldingen")
    return row


async def create_attachment(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    filename: str,
    content_type: str,
    content: bytes,
    storage_key: str,
    user_id: int | None,
    bilag_attachment_id: int | None = None,
) -> SkattemeldingAttachment:
    row = SkattemeldingAttachment(
        company_id=company.id,
        year=year,
        bilag_attachment_id=bilag_attachment_id,
        filename=filename[:255],
        content_type=content_type[:128],
        byte_size=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        storage_key=storage_key,
        created_by_user_id=user_id,
    )
    db.add(row)
    await db.flush()
    return row


async def delete_attachment(
    db: AsyncSession, *, company: Company, year: int, attachment_id: int
) -> SkattemeldingAttachment:
    row = await get_attachment(db, company=company, year=year, attachment_id=attachment_id)
    await db.delete(row)
    await db.flush()
    return row


# --- Asynchronous validation jobs (>10 MB) ----------------------------------------


async def create_validation_job(
    db: AsyncSession,
    *,
    company: Company,
    prepared: Prepared,
    melding: FetchedMelding,
    partsnummer: int,
    answers: upersonlig.Answers | personlig.EnkAnswers,
    nsp_xml: bytes,
    request_xml: bytes,
    job_id: str,
    status_value: str,
    user_id: int | None,
    forhaandsfastsetting: bool = False,
    schema_year: int | None = None,
    forhaandsfastsetting_format: str | None = None,
) -> SkattemeldingValidationJob:
    from myntos.skattemelding import service as skatt_service

    nsp = prepared.nsp
    stored_answers = (
        skatt_service.enk_answers_json(answers)
        if isinstance(answers, personlig.EnkAnswers)
        else skatt_service.answers_json(
            answers,
            forhaandsfastsetting=forhaandsfastsetting,
            schema_year=schema_year if schema_year is not None else nsp.effective_schema_year,
            forhaandsfastsetting_format=forhaandsfastsetting_format,
        )
    )
    job = SkattemeldingValidationJob(
        company_id=company.id,
        year=nsp.year,
        job_id=job_id[:128],
        status=status_value[:32],
        melding_id=melding.id[:64],
        partsnummer=partsnummer,
        request_xml=request_xml.decode("utf-8"),
        content_hash=skatt_service.prepared_content_hash(prepared, nsp_xml),
        answers=stored_answers,
        has_auditor=bool(prepared.auditor.has_auditor),
        forhaandsfastsetting=forhaandsfastsetting,
        aarsresultat=nsp.result,
        skattemessig_resultat=nsp.taxable_result,
        findings=[
            {"severity": f.severity.value, "code": f.code, "message": f.message}
            for f in prepared.findings
        ],
        created_by_user_id=user_id,
    )
    db.add(job)
    await db.flush()
    return job


async def get_validation_job(
    db: AsyncSession, *, company: Company, year: int, job_id: str
) -> SkattemeldingValidationJob:
    job = await db.scalar(
        select(SkattemeldingValidationJob).where(
            SkattemeldingValidationJob.company_id == company.id,
            SkattemeldingValidationJob.year == year,
            SkattemeldingValidationJob.job_id == job_id,
        )
    )
    if job is None:
        raise SkattemeldingValidationJobNotFoundError("finner ikke den asynkrone valideringsjobben")
    return job


async def record_validation_from_job(
    db: AsyncSession,
    *,
    job: SkattemeldingValidationJob,
    validation_xml: bytes,
    result: Validering,
) -> SkattemeldingFiling:
    filing = SkattemeldingFiling(
        company_id=job.company_id,
        year=job.year,
        status=(
            SkattemeldingStatus.VALIDERT if result.accepted else SkattemeldingStatus.AVVIST
        ).value,
        melding_id=job.melding_id,
        partsnummer=job.partsnummer,
        request_xml=job.request_xml,
        content_hash=job.content_hash,
        answers=job.answers,
        has_auditor=job.has_auditor,
        aarsresultat=job.aarsresultat,
        skattemessig_resultat=job.skattemessig_resultat,
        beregnet_skatt=result.computed_tax,
        findings=job.findings,
        validation_status=result.result[:64],
        validation_xml=validation_xml.decode("utf-8", errors="replace"),
        validated_at=utc_now(),
        created_by_user_id=job.created_by_user_id,
        documents=[],
    )
    db.add(filing)
    await db.flush()
    job.filing_id = filing.id
    job.status = "completed"
    job.error = None
    job.updated_at = utc_now()
    await db.flush()
    return filing

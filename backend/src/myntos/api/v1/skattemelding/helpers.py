"""Shared response builders, auth resolvers, and test-patchable seams for skattemelding."""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import HTTPException, Query, status
from fastapi.responses import JSONResponse

from myntos.api.deps import DbSession, Storage
from myntos.api.errors import localized_error_detail
from myntos.api.v1._altinn_inflight import (
    STALE_PENDING_ERROR_NB,
    is_pending_instance_marker,
    is_stale_pending_instance_marker,
)
from myntos.api.v1.skatt import government_login_for
from myntos.api.v1.systembruker import is_systemuser_available
from myntos.core.clock import oslo_today as _today
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.core.error_messages_en import localize_text
from myntos.core.urls import safe_https_url
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.altinn.models import CompanySystemUser
from myntos.domain.arsoppgjor.findings import Finding
from myntos.domain.identity.models import GovernmentLoginAttempt, User
from myntos.domain.ledger.models import Company
from myntos.integrations.altinn import systemregister
from myntos.integrations.altinn.tokens import AltinnToken, exchange_id_porten_token
from myntos.integrations.skatteetaten import client as skattemelding_integration
from myntos.skattemelding import (
    codes,
    envelope,
    naeringsspesifikasjon,
    personlig,
    schema,
    service,
    xmlwriter,
)
from myntos.skattemelding.errors import SkattemeldingNotSubmittableError
from myntos.skattemelding.models import (
    SkattemeldingAttachment,
    SkattemeldingFiling,
    SkattemeldingStatus,
    SkattemeldingValidationJob,
)

from .schemas import (
    AsyncValidationJobResponse,
    AvvikResponse,
    DocumentResponse,
    FilingResponse,
    FindingResponse,
    PersoninntektResponse,
    SkattemeldingAttachmentResponse,
    SkjermingsgrunnlagResponse,
    VeiledningResponse,
)

logger = logging.getLogger("myntos.api.v1.skattemelding")

_NO_LOGIN = "logg inn med ID-porten for å kontrollere og sende skattemeldingen"

# Skatteetaten's viewer for an instance, where the revisor confirms and where
# anyone with access sees the melding as Skatteetaten reads it. Two hosts, as
# everything of Skatteetaten's has; which one follows from the Altinn app the
# deployment files to, so a test filing never links to production.
_VIEWER = {
    "test": "https://skatt-test.sits.no/web/skattemelding-visning/altinn",
    "prod": "https://skatt.skatteetaten.no/web/skattemelding-visning/altinn",
}
_PORTAL = {
    "test": "https://skatt-test.sits.no/web/skattemeldingen",
    "prod": "https://skatt.skatteetaten.no/web/skattemeldingen",
}
_APP_ID = "skd/formueinntekt-skattemelding-v2"

_Year = Annotated[int | None, Query(ge=2000, le=2100)]

_PID_RE = re.compile(r"(?<![0-9])[0-9]{11}(?![0-9])")


def _attachment_response(row: SkattemeldingAttachment) -> SkattemeldingAttachmentResponse:
    return SkattemeldingAttachmentResponse(
        id=row.id,
        company_id=row.company_id,
        year=row.year,
        bilag_attachment_id=row.bilag_attachment_id,
        filename=row.filename,
        content_type=row.content_type,
        byte_size=row.byte_size,
        sha256=row.sha256,
        created_at=row.created_at,
    )


def _async_job_response(
    job: SkattemeldingValidationJob,
    *,
    filing: SkattemeldingFiling | None = None,
    is_enk: bool = False,
) -> AsyncValidationJobResponse:
    return AsyncValidationJobResponse(
        company_id=job.company_id,
        year=job.year,
        job_id=job.job_id,
        status=job.status,
        payload_bytes=len(job.request_xml.encode("utf-8")),
        poll_url=(
            f"/api/v1/companies/{job.company_id}/skattemelding/{job.year}"
            f"/validering-jobb/{job.job_id}/oppdater"
        ),
        filing=_filing_response(filing, is_enk=is_enk) if filing is not None else None,
        error=localize_text(job.error) if job.error else None,
    )


def _finding(finding: Finding) -> FindingResponse:
    return FindingResponse(
        severity=finding.severity.value, code=finding.code, message=localize_text(finding.message)
    )


def _redact_text(text: str) -> str:
    return _PID_RE.sub("<redacted-id>", text.replace("\x00", ""))


def _viewer_url(instance_id: str | None) -> str | None:
    if instance_id is None:
        return None
    app_url = get_settings().altinn_skattemelding_app_url or ""
    host = _VIEWER["test" if "tt02" in app_url else "prod"]
    return safe_https_url(f"{host}?appId={_APP_ID}&instansId={quote(instance_id, safe='/')}")


def _portal_url(year: int) -> str | None:
    app_url = get_settings().altinn_skattemelding_app_url or ""
    host = _PORTAL["test" if "tt02" in app_url else "prod"]
    return safe_https_url(f"{host}/{year}")


def _personinntekt_response(pi: personlig.Personinntekt | None) -> PersoninntektResponse | None:
    if pi is None:
        return None
    return PersoninntektResponse(
        skjermingsgrunnlag=[
            SkjermingsgrunnlagResponse(
                type=line.type,
                name=line.name,
                opening=line.opening,
                closing=line.closing,
                average=line.average,
                is_debt=line.is_debt,
            )
            for line in pi.skjermingsgrunnlag
        ],
        sum_foer_gjeld=pi.sum_foer_gjeld,
        sum_etter_gjeld=pi.sum_etter_gjeld,
        skjermingsrente=pi.skjermingsrente,
        skjermingsfradrag=pi.skjermingsfradrag,
        kapitalinntekt=pi.kapitalinntekt,
        kapitalkostnad=pi.kapitalkostnad,
        rentekostnad_foretaksgjeld=pi.rentekostnad_foretaksgjeld,
        antall_maaneder=pi.antall_maaneder,
        andel_innehaver=pi.andel_innehaver,
        beregnet_personinntekt=pi.beregnet_personinntekt,
        tilordnet_innehaver=pi.tilordnet_innehaver,
        skjermingsrente_foreloepig=pi.skjermingsrente_foreloepig,
    )


def _filing_response(
    filing: SkattemeldingFiling, *, current_hash: str | None = None, is_enk: bool = False
) -> FilingResponse:
    try:
        answer = envelope.parse_validation(filing.validation_xml.encode("utf-8"))
        avvik = [
            AvvikResponse(
                stage=item.stage,
                type=item.type,
                path=item.path,
                received=item.received,
                computed=item.computed,
            )
            for item in answer.avvik
        ]
        veiledninger = [
            VeiledningResponse(
                type=item.type,
                text=item.text,
                strategy=item.strategy,
                path=item.path,
                is_error=item.is_error,
            )
            for item in answer.veiledninger
        ]
        reasons = list(answer.reasons)
    except envelope.EnvelopeError:
        logger.exception("Stored skattemelding validation XML could not be parsed")
        avvik, veiledninger, reasons = [], [], []
    matches = None
    if current_hash is not None and filing.status == SkattemeldingStatus.VALIDERT.value:
        matches = current_hash == filing.content_hash
    stored = filing.answers or {}
    enk_filing = is_enk or "naeringstype" in stored
    enk_answers = service.enk_answers_from(stored) if enk_filing else None
    innsendingstype = (
        enk_answers.innsendingstype.value
        if enk_answers is not None
        else str(stored.get("innsendingstype") or envelope.Innsendingstype.KOMPLETT.value)
    )
    return FilingResponse(
        id=filing.id,
        company_id=filing.company_id,
        year=filing.year,
        status=filing.status,
        validation_status=filing.validation_status,
        validated_at=filing.validated_at,
        aarsresultat=filing.aarsresultat,
        skattemessig_resultat=filing.skattemessig_resultat,
        beregnet_skatt=filing.beregnet_skatt,
        has_auditor=filing.has_auditor,
        ytelser_til_aksjonaerer=bool(stored.get("ytelser_til_aksjonaerer")),
        forhaandsfastsetting=bool(stored.get("forhaandsfastsetting")),
        likvidasjonsvederlag=service.payout_from(stored),
        innsendingstype=innsendingstype,
        skatteetaten_portal_url=_portal_url(filing.year) if enk_filing else None,
        naeringstype=enk_answers.naeringstype if enk_answers is not None else None,
        kommunenummer=enk_answers.kommunenummer if enk_answers is not None else None,
        naeringsbeskrivelse=enk_answers.naeringsbeskrivelse if enk_answers is not None else None,
        antall_maaneder=enk_answers.antall_maaneder if enk_answers is not None else None,
        andel_innehaver=enk_answers.andel_innehaver if enk_answers is not None else None,
        findings=[
            FindingResponse(
                **{
                    **item,
                    "message": localize_text(str(item.get("message", ""))),
                }
            )
            if isinstance(item, dict) and "message" in item
            else FindingResponse(**item)
            for item in filing.findings
        ],
        avvik=avvik,
        veiledninger=veiledninger,
        reasons=reasons,
        matches_books=matches,
        altinn_instance_id=(
            None
            if is_pending_instance_marker(filing.altinn_instance_id)
            else filing.altinn_instance_id
        ),
        viewer_url=_viewer_url(
            None
            if is_pending_instance_marker(filing.altinn_instance_id)
            else filing.altinn_instance_id
        ),
        submitted_at=filing.submitted_at,
        submitted_by_name=filing.submitted_by_name,
        outcome=filing.outcome,
        outcome_text=filing.outcome_text,
        feedback_received_at=filing.feedback_received_at,
        error=localize_text(filing.error) if filing.error else None,
        documents=[
            DocumentResponse(
                data_type=d.data_type,
                filename=d.filename,
                content_type=d.content_type,
                byte_size=d.byte_size,
                fetched_at=d.fetched_at,
            )
            for d in filing.documents
        ],
    )


def _submission_configured() -> bool:
    try:
        skattemelding_integration.build_client()
    except skattemelding_integration.SkatteetatenNotConfiguredError:
        return False
    return True


def _client() -> skattemelding_integration.SkattemeldingClient:
    try:
        return skattemelding_integration.build_client()
    except skattemelding_integration.SkatteetatenNotConfiguredError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="innsending av skattemelding er ikke satt opp på denne installasjonen",
        ) from None


def _default_year(company: Company, today: date) -> int:
    """A wound-up company's last year; else last year when Myntos can file it, else the newest."""
    years = service.supported_years_for(company)
    if company.wound_up_on is not None and company.wound_up_on.year in years:
        return company.wound_up_on.year
    return today.year - 1 if today.year - 1 in years else years[-1]


def _enk_details_for(
    prepared: service.Prepared, answers: personlig.EnkAnswers
) -> naeringsspesifikasjon.EnkDocumentDetails:
    pi, _ = personlig.compute_personinntekt(
        prepared.nsp, accounts=prepared.accounts, answers=answers
    )
    return personlig.document_details(
        prepared.nsp, answers=answers, personinntekt=pi, formue_values=prepared.formue
    )


def _current_hash_for(prepared: service.Prepared, filing: SkattemeldingFiling) -> str | None:
    """The hash the books + manual overrides give now for ``filing``'s partsnummer and options."""
    try:
        stored = filing.answers or {}
        if prepared.nsp.is_enk:
            enk_details = _enk_details_for(prepared, service.enk_answers_from(stored))
            nsp_xml = service.naeringsspesifikasjon_xml(
                prepared.nsp, partsnummer=filing.partsnummer, enk_details=enk_details
            )
            return service.prepared_content_hash(prepared, nsp_xml)
        filing_schema_year = service.schema_year_from(stored, default=filing.year)
        if filing_schema_year not in service.supported_years():
            return None
        effective = (
            service.rebuild_for_schema_year(prepared, schema_year=filing_schema_year)
            if filing_schema_year != prepared.nsp.effective_schema_year
            else prepared
        )
        nsp_xml = service.naeringsspesifikasjon_xml(
            effective.nsp,
            partsnummer=filing.partsnummer,
            schema_year=filing_schema_year,
        )
        return service.prepared_content_hash(effective, nsp_xml)
    except (xmlwriter.DocumentError, schema.SchemaError, codes.CodeListError, ValueError):
        logger.exception("Could not compute current skattemelding content hash")
        return None


def _log_validation_rejected(
    *,
    company_id: int,
    year: int,
    schema_year: int,
    forhaandsfastsetting: bool,
    is_enk: bool,
    result: envelope.Validering,
) -> None:
    """Log Skatteetaten's ``validertMedFeil`` at ERROR so filing failures reach /drift/.

    Uses a static log template with enum codes only (reasons and
    ``veiledningstype``), never taxpayer text, amounts, orgnr, or fødselsnummer
    (docs/operator.md).
    """
    logger.error(
        "Skatteetaten rejected skattemelding validation (%s) for company %s year %s "
        "(schema_year=%s, forhaandsfastsetting=%s, enk=%s, reasons=%s, errors=%s)",
        result.result,
        company_id,
        year,
        schema_year,
        forhaandsfastsetting,
        is_enk,
        ",".join(result.reasons) or "none",
        ",".join(item.type for item in result.errors) or "none",
    )


def _is_as(company: Company) -> bool:
    return (company.organisation_form or "").strip().upper() == "AS"


async def _approved_skattemelding_systemuser(
    db: DbSession, company: Company
) -> CompanySystemUser | None:
    """Approved Altinn 3 systembruker for AS skattemelding read/validate calls, or None.

    Strictly restricted to AS companies with an orgnr when systembruker is
    configured on this deployment. ENK returns always file on the owner's
    personal fødselsnummer and therefore never use systembruker.
    """
    if not _is_as(company) or not company.has_orgnr or not is_systemuser_available(get_settings()):
        return None
    return await systemuser_service.approved_for_resource(
        db, company, systemregister.SKATTEMELDING_RESOURCE
    )


@dataclass(frozen=True)
class _SkatteetatenAuth:
    """Resolved Skatteetaten auth for read/validate calls: ID-porten or AS systembruker."""

    attempt: GovernmentLoginAttempt | None = None
    id_porten_token: str | None = None
    systemuser_org: str | None = None
    external_ref: str | None = None


def _call_today() -> date:
    """Dispatch through ``myntos.api.v1.skattemelding._today`` so test monkeypatches apply."""
    mod = sys.modules.get("myntos.api.v1.skattemelding")
    fn: Callable[[], date] = getattr(mod, "_today", _today)
    return fn()


def _call_client() -> skattemelding_integration.SkattemeldingClient:
    """Dispatch through ``myntos.api.v1.skattemelding._client`` so test monkeypatches apply."""
    mod = sys.modules.get("myntos.api.v1.skattemelding")
    fn: Callable[[], skattemelding_integration.SkattemeldingClient] = getattr(
        mod, "_client", _client
    )
    return fn()


async def _call_government_login_for(
    db: DbSession,
    user: User,
    *,
    missing: str,
    purpose: Any = None,
) -> tuple[Any, str]:
    """Dispatch through ``myntos.api.v1.skattemelding.government_login_for`` for monkeypatches."""
    mod = sys.modules.get("myntos.api.v1.skattemelding")
    fn: Callable[..., Awaitable[tuple[Any, str]]] = getattr(
        mod, "government_login_for", government_login_for
    )
    return await fn(db, user, missing=missing, purpose=purpose)


async def _call_exchange_id_porten_token(government_token: str) -> AltinnToken:
    """Dispatch through ``myntos.api.v1.skattemelding.exchange_id_porten_token``."""
    mod = sys.modules.get("myntos.api.v1.skattemelding")
    fn: Callable[[str], Awaitable[AltinnToken]] = getattr(
        mod, "exchange_id_porten_token", exchange_id_porten_token
    )
    return await fn(government_token)


async def _resolve_read_or_validate_auth(
    db: DbSession,
    company: Company,
    user: User,
    *,
    missing: str,
) -> _SkatteetatenAuth:
    """Use an active ID-porten login when present, else fall back to AS systembruker.

    Never used for final submission (``POST .../innsendinger/{id}/send``), which
    always requires personal ID-porten by Skatteetaten policy. ENK companies
    always require ID-porten on every Skatteetaten call because they file on the
    owner's fødselsnummer.
    """
    try:
        attempt, token = await _call_government_login_for(
            db, user, missing=missing, purpose="skattemelding"
        )
        return _SkatteetatenAuth(attempt=attempt, id_porten_token=token)
    except HTTPException as idp_error:
        if idp_error.status_code not in (
            status.HTTP_409_CONFLICT,
            status.HTTP_503_SERVICE_UNAVAILABLE,
        ):
            raise
        sys_user = await _approved_skattemelding_systemuser(db, company)
        if sys_user is not None and company.orgnr:
            return _SkatteetatenAuth(
                systemuser_org=company.orgnr,
                external_ref=sys_user.external_ref,
            )
        raise


def _require_pid(attempt: GovernmentLoginAttempt | None) -> str:
    """The 11-digit fødselsnummer of the logged-in ID-porten user, for ENK filings."""
    from myntos.api.v1.skatt import open_attempt_pid

    pid = (open_attempt_pid(attempt) or "").strip()
    if len(pid) != 11 or not pid.isascii() or not pid.isdigit():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "ID-porten-innloggingen mangler fødselsnummer. Logg inn med ID-porten på nytt "
                "for å kontrollere og sende skattemeldingen for et enkeltpersonforetak."
            ),
        )
    return pid


@dataclass(frozen=True)
class UploadedAnswerDoc:
    filename: str
    content_type: str
    content: bytes
    storage_key: str


async def upload_answer_blob(
    storage: Storage,
    answer: skattemelding_integration.SkattemeldingAnswer,
    *,
    already_stored: bool,
) -> UploadedAnswerDoc | None:
    """Upload Skatteetaten's feedback XML to object storage BEFORE locking DB."""
    if answer.content is None or already_stored:
        return None
    element = answer.element
    media = ((element.content_type if element else None) or "application/xml").split(";")[0].strip()
    filename = (element.filename if element else None) or "tilbakemelding.xml"
    key = await storage.save(content=answer.content, filename=filename, content_type=media)
    return UploadedAnswerDoc(
        filename=filename,
        content_type=media,
        content=answer.content,
        storage_key=key,
    )


async def record_answer_document(
    db: DbSession,
    filing: SkattemeldingFiling,
    answer: skattemelding_integration.SkattemeldingAnswer,
    uploaded: UploadedAnswerDoc | None,
) -> list[str]:
    """Attach a pre-uploaded feedback blob under lock; return orphaned duplicate keys."""
    have = {document.data_type for document in filing.documents}
    orphan_keys: list[str] = []
    if uploaded is not None:
        if skattemelding_integration.FEEDBACK_DATA_TYPE in have:
            orphan_keys.append(uploaded.storage_key)
        else:
            await service.record_document(
                db,
                filing,
                data_type=skattemelding_integration.FEEDBACK_DATA_TYPE,
                filename=uploaded.filename,
                content_type=uploaded.content_type,
                content=uploaded.content,
                storage_key=uploaded.storage_key,
            )
    already_received = filing.status == SkattemeldingStatus.MOTTATT.value
    label, text = answer.outcome
    if label is not None and (not already_received or answer.content is not None):
        filing.outcome = label.replace("\x00", "")[:255]
        filing.outcome_text = text.replace("\x00", "") if text is not None else None
    if answer.content is not None:
        try:
            final = envelope.parse_validation(answer.content)
        except envelope.EnvelopeError:
            logger.exception("Skatteetaten final skattemelding feedback XML could not be parsed")
            final = None
        if final is not None and final.computed_tax is not None:
            filing.beregnet_skatt = final.computed_tax
        filing.status = SkattemeldingStatus.MOTTATT.value
        if filing.feedback_received_at is None:
            filing.feedback_received_at = utc_now()
    elif not already_received:
        if answer.waits_for_revisor:
            filing.status = SkattemeldingStatus.HOS_REVISOR.value
        elif filing.status == SkattemeldingStatus.HOS_REVISOR.value:
            filing.status = SkattemeldingStatus.SENDT.value
    await db.flush()
    return orphan_keys


def refuse_if_already_filed(
    filings: list[SkattemeldingFiling],
    filing: SkattemeldingFiling,
    *,
    erstatning: bool,
) -> None:
    already_filed = service.latest_filed(filings)
    if already_filed is None or erstatning:
        return
    if already_filed.content_hash == filing.content_hash:
        raise SkattemeldingNotSubmittableError(
            f"skattemeldingen for {filing.year} er allerede sendt med de samme tallene. "
            "Gjør endringer i regnskapet eller grunnlaget og bekreft erstatningsmelding "
            "hvis du skal sende en ny"
        )
    raise SkattemeldingNotSubmittableError(
        f"skattemeldingen for {filing.year} er allerede sendt til Skatteetaten. "
        "Bekreft eksplisitt erstatningsmelding (erstatning=true) for å erstatte den "
        "tidligere innsendingen"
    )


def refuse_if_inflight_skattemelding(
    filings: list[SkattemeldingFiling],
    *,
    exclude_filing_id: int | None = None,
    recover: bool = False,
) -> None:
    """Stop concurrent sends for the same income year while an instance is in flight."""
    for existing in filings:
        if exclude_filing_id is not None and existing.id == exclude_filing_id:
            continue
        if (
            existing.status != SkattemeldingStatus.VALIDERT.value
            or existing.altinn_instance_id is None
        ):
            continue
        if is_stale_pending_instance_marker(
            existing.altinn_instance_id, fallback_started_at=existing.validated_at
        ):
            if recover:
                existing.altinn_instance_id = None
                existing.status = SkattemeldingStatus.FEILET.value
                existing.error = STALE_PENDING_ERROR_NB
            continue
        raise SkattemeldingNotSubmittableError(
            "det pågår allerede en innsending av skattemelding for dette året; "
            "kontroller status i Altinn før du prøver igjen"
        )


def failed_skattemelding_response(
    filing: SkattemeldingFiling, message: str, *, is_enk: bool = False
) -> JSONResponse:
    """A 502 that keeps the row: see ``skattemelding.submission`` docstring."""
    filing.status = SkattemeldingStatus.FEILET.value
    filing.error = _redact_text(message)[:1000]
    detail = (
        "Ingenting ble sendt: Altinn fikk ikke opprettet innsendingen. "
        "Kontroller skattemeldingen på nytt og send igjen."
        if filing.altinn_instance_id is None
        else "Innsendingen stoppet underveis. Ingenting er bekreftet sendt. "
        "Se i innboksen til selskapet på altinn.no før du prøver igjen, "
        "og kontroller skattemeldingen på nytt."
    )
    return JSONResponse(
        status_code=status.HTTP_502_BAD_GATEWAY,
        content={
            "detail": localized_error_detail("submission_failed", detail),
            "code": "submission_failed",
            "filing": _filing_response(filing, is_enk=is_enk).model_dump(mode="json"),
        },
    )

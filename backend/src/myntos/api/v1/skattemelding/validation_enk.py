"""ENK-specific validation flow invoked by :func:`validation.validate_year`."""

from __future__ import annotations

from dataclasses import replace

from fastapi import HTTPException, status
from fastapi.responses import JSONResponse

from myntos.api.deps import DbSession
from myntos.db.session import release_db_before_io
from myntos.domain.identity.models import User
from myntos.domain.ledger.models import Company
from myntos.integrations.skatteetaten import client as skattemelding_integration
from myntos.skattemelding import (
    codes,
    envelope,
    personlig,
    schema,
    service,
    xmlwriter,
)
from myntos.skattemelding.errors import (
    SkattemeldingAnswerRequiredError,
    SkattemeldingNotReadyError,
)

from .auth_guards import (
    lock_company_for_skattemelding_write,
    verify_company_for_skattemelding_write,
)
from .helpers import (
    _NO_LOGIN,
    _async_job_response,
    _call_client,
    _call_government_login_for,
    _filing_response,
    _log_validation_rejected,
    _require_pid,
    logger,
)
from .schemas import FilingResponse, ValidationPayload

_CHECK_FEATURE = "Kontroll av skattemelding hos Skatteetaten"


def _log_remote_error(action: str, company_id: int, error: Exception) -> None:
    logger.exception(
        "skattemelding %s failed for company %s (%s, status=%s, code=%s)",
        action,
        company_id,
        type(error).__name__,
        getattr(error, "status_code", None),
        getattr(error, "error_code", None),
    )


async def validate_enk_year(
    *,
    payload: ValidationPayload,
    company: Company,
    user: User,
    db: DbSession,
    prepared: service.Prepared,
    year: int,
    orgnr: str,
    company_id: int,
    membership_id: int,
    user_id: int,
    session_id: int | None,
    agent_key_id: int | None,
) -> FilingResponse | JSONResponse:
    """Fetch personal skattemelding, merge ENK næringsspesifikasjon, and validate."""
    valid_naeringstyper = codes.by_code(year, codes.NAERINGSTYPE)
    chosen_naeringstype = (
        payload.naeringstype or prepared.naeringstype_forslag or personlig.DEFAULT_NAERINGSTYPE
    )
    if chosen_naeringstype not in valid_naeringstyper:
        raise SkattemeldingAnswerRequiredError(
            f"ugyldig næringstype «{chosen_naeringstype}» for {year}"
        )
    chosen_innsendingstype = (
        envelope.Innsendingstype(payload.innsendingstype)
        if payload.innsendingstype is not None
        else envelope.Innsendingstype.IKKE_KOMPLETT
    )
    enk_answers = personlig.EnkAnswers(
        naeringstype=chosen_naeringstype,
        kommunenummer=payload.kommunenummer or prepared.kommunenummer_forslag,
        naeringsbeskrivelse=(
            (payload.naeringsbeskrivelse or prepared.naeringsbeskrivelse_forslag or "").strip()
            or None
        ),
        innsendingstype=chosen_innsendingstype,
        antall_maaneder=(
            payload.antall_maaneder
            if payload.antall_maaneder is not None
            else (prepared.antall_maaneder_forslag or personlig.DEFAULT_MONTHS)
        ),
        andel_innehaver=(
            payload.andel_innehaver
            if payload.andel_innehaver is not None
            else (prepared.andel_innehaver_forslag or personlig.DEFAULT_OWNER_SHARE)
        ),
    )
    client = _call_client()
    attempt, government_token = await _call_government_login_for(
        db, user, missing=_NO_LOGIN, purpose="skattemelding"
    )
    pid = _require_pid(attempt)
    await release_db_before_io(db)
    try:
        fetched_raw = await client.fetch(
            inntektsaar=year, identifier=pid, id_porten_token=government_token
        )
        fetched = envelope.parse_fetch(fetched_raw)
        partsnummer = fetched.partsnummer
    except (skattemelding_integration.SkatteetatenError, envelope.EnvelopeError) as error:
        _log_remote_error("fetch", company_id, error)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Skatteetaten svarte ikke med skattemeldingen for året. Prøv igjen om litt.",
        ) from error
    if partsnummer is None or not fetched.personal:
        logger.error(
            "company %s: Skatteetaten served %s without a personal partsreferanse",
            company_id,
            fetched.type,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="skattemeldingen Skatteetaten sendte er ikke en personlig skattemelding",
        )
    pi, pi_findings = personlig.compute_personinntekt(
        prepared.nsp, accounts=prepared.accounts, answers=enk_answers
    )
    enk_details = personlig.document_details(
        prepared.nsp, answers=enk_answers, personinntekt=pi, formue_values=prepared.formue
    )
    jordbruksfradrag_xml = (
        personlig.JordbruksfradragXmlInput(
            vilkaar_oppfylt=prepared.farm_tax_card.jordbruksfradrag.vilkaar_oppfylt,
            kommunenummer=(prepared.farm_tax_card.kommunenummer or enk_answers.kommunenummer),
        )
        if prepared.farm_tax_card is not None and prepared.farm_tax_card.saved
        else None
    )
    try:
        nsp_xml = service.naeringsspesifikasjon_xml(
            prepared.nsp, partsnummer=partsnummer, enk_details=enk_details
        )
        completed, added_findings = personlig.complete(
            fetched, prepared.nsp, jordbruksfradrag=jordbruksfradrag_xml
        )
        request = envelope.request_xml(
            year=year,
            melding=replace(fetched, content=completed),
            naeringsspesifikasjon=nsp_xml,
            innsendingstype=enk_answers.innsendingstype,
            tin=None,
            forhaandsfastsetting=False,
        )
    except (
        xmlwriter.DocumentError,
        schema.SchemaError,
        codes.CodeListError,
        envelope.EnvelopeError,
    ) as error:
        logger.exception("company %s: the ENK skattemelding could not be written", company_id)
        raise SkattemeldingNotReadyError(
            "Myntos klarte ikke å lage skattemeldingen fra regnskapet. Det er en feil i "
            "Myntos; meld den gjerne under Meld feil eller ønsker."
        ) from error
    prepared = replace(
        prepared,
        findings=(
            *prepared.findings,
            *(f for f in (*pi_findings, *added_findings) if f not in prepared.findings),
        ),
    )
    await verify_company_for_skattemelding_write(
        db,
        company_id=company_id,
        membership_id=membership_id,
        user_id=user_id,
        session_id=session_id,
        agent_key_id=agent_key_id,
        feature=_CHECK_FEATURE,
        expected_orgnr=orgnr,
        expected_is_enk=True,
    )
    await release_db_before_io(db)
    if skattemelding_integration.should_use_async(request):
        try:
            async_handle = await client.validate_async_start(
                inntektsaar=year,
                identifier=pid,
                payload=request,
                id_porten_token=government_token,
            )
        except skattemelding_integration.SkatteetatenError as error:
            _log_remote_error("async validation start", company_id, error)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=(
                    "Skatteetatens asynkrone kontroll av skattemeldingen svarte ikke. "
                    "Prøv igjen om litt."
                ),
            ) from error
        fresh_company, _, fresh_user = await lock_company_for_skattemelding_write(
            db,
            company_id=company_id,
            membership_id=membership_id,
            user_id=user_id,
            session_id=session_id,
            agent_key_id=agent_key_id,
            feature=_CHECK_FEATURE,
            expected_orgnr=orgnr,
            expected_is_enk=True,
        )
        job = await service.create_validation_job(
            db,
            company=fresh_company,
            prepared=prepared,
            melding=fetched,
            partsnummer=partsnummer,
            answers=enk_answers,
            nsp_xml=nsp_xml,
            request_xml=request,
            job_id=async_handle.job_id,
            status_value=async_handle.status,
            user_id=fresh_user.id,
            forhaandsfastsetting=False,
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=_async_job_response(job, is_enk=True).model_dump(mode="json"),
        )
    try:
        answer = await client.validate(
            inntektsaar=year,
            identifier=pid,
            payload=request,
            id_porten_token=government_token,
        )
        result = envelope.parse_validation(answer.content)
    except (skattemelding_integration.SkatteetatenError, envelope.EnvelopeError) as error:
        _log_remote_error("validation", company_id, error)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Skatteetatens kontroll av skattemeldingen svarte ikke. Prøv igjen om litt.",
        ) from error
    fresh_company, _, fresh_user = await lock_company_for_skattemelding_write(
        db,
        company_id=company_id,
        membership_id=membership_id,
        user_id=user_id,
        session_id=session_id,
        agent_key_id=agent_key_id,
        feature=_CHECK_FEATURE,
        expected_orgnr=orgnr,
        expected_is_enk=True,
    )
    if not result.accepted:
        _log_validation_rejected(
            company_id=fresh_company.id,
            year=year,
            schema_year=prepared.nsp.effective_schema_year,
            forhaandsfastsetting=False,
            is_enk=True,
            result=result,
        )
    filing = await service.record_validation(
        db,
        company=fresh_company,
        prepared=prepared,
        melding=fetched,
        partsnummer=partsnummer,
        answers=enk_answers,
        nsp_xml=nsp_xml,
        request_xml=request,
        validation_xml=answer.content,
        result=result,
        user_id=fresh_user.id,
        forhaandsfastsetting=False,
    )
    return _filing_response(filing, is_enk=True)

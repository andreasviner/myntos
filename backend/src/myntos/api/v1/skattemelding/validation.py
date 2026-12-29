"""Skattemelding validation (sync and async polling) routes."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, status
from fastapi.responses import JSONResponse
from sqlalchemy import select

from myntos.api.deps import KEY_READ, CurrentCompany, CurrentUser, DbSession, key_send
from myntos.auth.maskinporten.client import MaskinportenError
from myntos.core.clock import utc_now
from myntos.db.session import release_db_before_io
from myntos.domain.arsoppgjor.findings import Severity
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.domain.verdipapirer import service as verdipapirer_service
from myntos.integrations.skatteetaten import client as skattemelding_integration
from myntos.skattemelding import (
    codes,
    envelope,
    forhaandsfastsetting,
    schema,
    service,
    upersonlig,
    xmlwriter,
)
from myntos.skattemelding.errors import (
    SkattemeldingAnswerRequiredError,
    SkattemeldingNotReadyError,
    SkattemeldingValidationJobNotFoundError,
    SkattemeldingYearNotSupportedError,
)
from myntos.skattemelding.models import SkattemeldingValidationJob

from .auth_guards import (
    lock_company_for_skattemelding_write,
    verify_company_for_skattemelding_write,
)
from .helpers import (
    _NO_LOGIN,
    _async_job_response,
    _call_client,
    _call_today,
    _filing_response,
    _log_validation_rejected,
    _redact_text,
    _resolve_read_or_validate_auth,
    logger,
)
from .schemas import AsyncValidationJobResponse, FilingResponse, ValidationPayload
from .validation_enk import validate_enk_year

router = APIRouter(tags=["skattemelding"])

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


@router.post(
    "/companies/{company_id}/skattemelding/kontroll",
    response_model=None,
    openapi_extra=key_send(
        "sende skattemeldingen til kontroll hos Skatteetaten",
        id_porten=True,
        id_porten_purpose="skattemelding",
    ),
)
async def validate_year(
    payload: ValidationPayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> FilingResponse | JSONResponse:
    """Have Skatteetaten check the skattemelding («Kontroller hos Skatteetaten»). Files nothing.

    **A key's request always waits for its person** (``key_send``): 202
    ``approval_pending``, whatever the key may do on its own. The key needs
    ``post``, on its own or by asking. Approved on /godkjenning/, it runs with
    the person's own ID-porten login, which they must hold when they approve,
    as if they had pressed the button themselves: what Skatteetaten is told is
    the person's to say, by Skatteetaten's policy, and nothing leaves Myntos
    without a person's yes (docs/agents-and-api.md rule 5).

    For an **aksjeselskap (AS)**, it builds the næringsspesifikasjon from the
    books, fetches the company's current ``skattemeldingUpersonlig`` on orgnr,
    adds formue and ``ytelser_til_aksjonaerer`` (required for AS), sends the
    pair to Skatteetaten's validation, and stores the exact envelope as a new
    filing (``validert`` or ``avvist``). When the caller has an active
    ID-porten login (``purpose="skattemelding"``), that login is used;
    otherwise an AS with an approved Altinn 3 systembruker covering
    ``app_skd_formueinntekt-skattemelding-v2`` authenticates validation via
    Maskinporten systembruker without requiring ID-porten (final submission
    via ``.../innsendinger/{filing_id}/send`` still always requires personal
    ID-porten).

    For an **enkeltpersonforetak (ENK)**, it fetches the logged-in owner's
    personal ``skattemeldingPersonlig`` on their fødselsnummer from ID-porten
    (never orgnr), preserves every personal item untouched (salary, bank
    accounts, loans, deductions), builds the ENK næringsspesifikasjon
    (including beregnet personinntekt, skjermingsgrunnlag, and omløpsmidler),
    and validates with ``innsendingstype`` (default ``ikkeKomplett`` so the
    owner finishes personal items on skatteetaten.no, or ``komplett``). Optional
    ENK fields ``naeringstype``, ``kommunenummer``, ``naeringsbeskrivelse``,
    ``antall_maaneder``, and ``andel_innehaver`` default to the suggestions
    returned by ``GET /companies/{company_id}/skattemelding``.

    **A wound-up AS's last year** (``forhaandsfastsetting`` in ``GET
    /companies/{company_id}/skattemelding``) can be checked the day after its
    last day and needs ``likvidasjonsvederlag`` in whole kroner (0 when
    nothing). For a company Enhetsregisteret has deleted, the body also needs
    ``revisor`` when ``revisor_unknown`` is true.

    Refusals: 409 ``skattemelding_not_ready`` while the year's review has a
    ``feil`` (the message lists them); 422 ``skattemelding_year_not_supported``
    for a year Myntos cannot file or one not over yet; 422
    ``skattemelding_answer_required`` when a required answer is missing or
    invalid; 409 ``skattemelding_not_available`` when Skatteetaten is still
    preparing a forhåndsfastsetting melding or refuses to prepare one; 404
    ``financial_year_not_found``; 409 without a code when the person has no
    valid ID-porten login (or no fødselsnummer on an ENK login); 502 when
    Skatteetaten does not answer or answers something unreadable; 503 when this
    installation cannot file. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    company = context.company
    require_non_test_company(company, feature="Kontroll av skattemelding hos Skatteetaten")
    orgnr = require_company_orgnr(company, feature="Skattemelding for næringsdrivende (AS/ENK)")
    year = payload.aar
    today = _call_today()
    try:
        service.require_supported(year, company=company)
    except SkattemeldingYearNotSupportedError:
        supported = service.supported_years()
        if supported and year > max(supported) and service.is_over(company, year, today):
            logger.error(
                "Skattemelding check requested for unsupported new income year %s "
                "(supported=%s, final=%s)",
                year,
                supported,
                service.is_final(company, year),
            )
        raise
    if not service.is_over(company, year, today):
        first = service.last_day(company, year) + timedelta(days=1)
        raise SkattemeldingYearNotSupportedError(
            f"skattemeldingen for {year} kan kontrolleres fra {first:%d.%m.%Y}"
        )
    er_enk = service.is_enk(company)
    final = service.is_final(company, year)
    prepared = await service.prepare(
        db, company=company, year=year, user=user, auditor_answer=payload.revisor
    )
    if prepared.auditor.deleted and prepared.auditor.has_auditor is None:
        raise SkattemeldingAnswerRequiredError(
            "svar på om selskapet hadde revisor: Enhetsregisteret viser ikke lenger rollene "
            "i et slettet selskap"
        )
    if prepared.blocked:
        raise SkattemeldingNotReadyError(
            " ".join(f.message for f in prepared.findings if f.severity is Severity.FEIL)
        )
    company_id = company.id
    membership_id = context.membership.id
    user_id = user.id
    session_id = context.session.id if context.session is not None else None
    agent_key_id = context.agent_key.id if context.agent_key is not None else None
    if er_enk:
        return await validate_enk_year(
            payload=payload,
            company=company,
            user=user,
            db=db,
            prepared=prepared,
            year=year,
            orgnr=orgnr,
            company_id=company_id,
            membership_id=membership_id,
            user_id=user_id,
            session_id=session_id,
            agent_key_id=agent_key_id,
        )

    if payload.ytelser_til_aksjonaerer is None:
        raise SkattemeldingAnswerRequiredError(
            "svar på om selskapet skal rapportere opplysninger om ytelser mellom selskap og "
            "aksjonær"
        )
    if payload.innsendingstype == envelope.Innsendingstype.IKKE_KOMPLETT.value:
        raise SkattemeldingAnswerRequiredError(
            "et aksjeselskap kan bare levere komplett skattemelding"
        )
    if final and payload.likvidasjonsvederlag is None:
        raise SkattemeldingAnswerRequiredError(
            "oppgi hva aksjonærene fikk utbetalt til sammen da selskapet ble oppløst "
            "(likvidasjonsvederlag), i hele kroner. Fikk de ingenting, oppgi 0"
        )
    client = _call_client()
    auth = await _resolve_read_or_validate_auth(db, company, user, missing=_NO_LOGIN)
    await release_db_before_io(db)
    try:
        if auth.systemuser_org is not None:
            fetched = await forhaandsfastsetting.fetch_for_check(
                client,
                orgnr=orgnr,
                year=year,
                token=auth.id_porten_token,
                final=final,
                today=today,
                systemuser_org=auth.systemuser_org,
                external_ref=auth.external_ref,
            )
        else:
            fetched = await forhaandsfastsetting.fetch_for_check(
                client,
                orgnr=orgnr,
                year=year,
                token=auth.id_porten_token,
                final=final,
                today=today,
            )
        partsnummer = fetched.partsnummer
        # Parse inner XML inside the 502 error boundary so malformed XML never 500s.
        _ = fetched.forhaandsfastsetting_format
    except (
        skattemelding_integration.SkatteetatenError,
        MaskinportenError,
        envelope.EnvelopeError,
    ) as error:
        # At ERROR, as every failure on the way to Skatteetaten in this file,
        # so the operator's page and mail have it (docs/operator.md).
        _log_remote_error("fetch", company_id, error)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Skatteetaten svarte ikke med skattemeldingen for året. Prøv igjen om litt.",
        ) from error
    if partsnummer is None or fetched.personal:
        logger.error(
            "company %s: Skatteetaten served %s without a partsnummer", company_id, fetched.type
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="skattemeldingen Skatteetaten sendte er ikke et selskaps skattemelding",
        )
    assessment = forhaandsfastsetting.resolve_format(fetched, final=final, year=year)
    early = assessment.early
    schema_year = assessment.schema_year
    if schema_year != prepared.nsp.effective_schema_year:
        prepared = service.rebuild_for_schema_year(prepared, schema_year=schema_year)
        if prepared.blocked:
            logger.error(
                "forhåndsfastsetting rebuild for company %s year %s using schema year %s "
                "blocked (%s)",
                company.id,
                year,
                schema_year,
                ",".join(f.code for f in prepared.findings if f.severity is Severity.FEIL),
            )
            raise SkattemeldingNotReadyError(
                " ".join(f.message for f in prepared.findings if f.severity is Severity.FEIL)
            )
    if early:
        logger.info(
            "forhåndsfastsetting check for company %s year %s using format %s (schema_year=%s)",
            company.id,
            year,
            assessment.format_type,
            schema_year,
        )
    answers = upersonlig.Answers(
        benefits_with_shareholders=payload.ytelser_til_aksjonaerer,
        wound_up=final,
        liquidation_payout=payload.likvidasjonsvederlag if early else None,
    )
    try:
        nsp_xml = service.naeringsspesifikasjon_xml(
            prepared.nsp, partsnummer=partsnummer, schema_year=schema_year
        )
        completed, added_findings = upersonlig.complete(
            fetched,
            prepared.nsp,
            answers,
            valuations=verdipapirer_service.to_formue_entries(prepared.formue_valuations),
            schema_year=schema_year,
            fremfoert_underskudd=prepared.fremfoert_underskudd,
        )
        request = envelope.request_xml(
            year=year,
            melding=replace(fetched, content=completed),
            naeringsspesifikasjon=nsp_xml,
            innsendingstype=envelope.Innsendingstype.KOMPLETT,
            tin=orgnr,
            forhaandsfastsetting=early,
        )
    except (
        xmlwriter.DocumentError,
        schema.SchemaError,
        codes.CodeListError,
        envelope.EnvelopeError,
    ) as error:
        # A builder bug, never the person's doing: said as one, and logged
        # with the path the writer refused.
        logger.exception(
            "company %s: the skattemelding could not be written (year=%s, schema_year=%s)",
            company.id,
            year,
            schema_year,
        )
        raise SkattemeldingNotReadyError(
            "Myntos klarte ikke å lage skattemeldingen fra regnskapet. Det er en feil i Myntos; "
            "meld den gjerne under Meld feil eller ønsker."
        ) from error
    # The merknader about sections the melding already had go with the rest.
    prepared = replace(
        prepared,
        findings=(
            *prepared.findings,
            *(f for f in added_findings if f not in prepared.findings),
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
        expected_is_enk=False,
    )
    await release_db_before_io(db)
    if skattemelding_integration.should_use_async(request):
        try:
            if auth.systemuser_org is not None:
                async_handle = await client.validate_async_start(
                    inntektsaar=year,
                    identifier=orgnr,
                    payload=request,
                    id_porten_token=auth.id_porten_token,
                    systemuser_org=auth.systemuser_org,
                    external_ref=auth.external_ref,
                )
            else:
                async_handle = await client.validate_async_start(
                    inntektsaar=year,
                    identifier=orgnr,
                    payload=request,
                    id_porten_token=auth.id_porten_token,
                )
        except (skattemelding_integration.SkatteetatenError, MaskinportenError) as error:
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
            expected_is_enk=False,
        )
        job = await service.create_validation_job(
            db,
            company=fresh_company,
            prepared=prepared,
            melding=fetched,
            partsnummer=partsnummer,
            answers=answers,
            nsp_xml=nsp_xml,
            request_xml=request,
            job_id=async_handle.job_id,
            status_value=async_handle.status,
            user_id=fresh_user.id,
            forhaandsfastsetting=early,
            schema_year=schema_year,
            forhaandsfastsetting_format=assessment.format_type,
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=_async_job_response(job).model_dump(mode="json"),
        )
    try:
        if auth.systemuser_org is not None:
            answer = await client.validate(
                inntektsaar=year,
                identifier=orgnr,
                payload=request,
                id_porten_token=auth.id_porten_token,
                systemuser_org=auth.systemuser_org,
                external_ref=auth.external_ref,
            )
        else:
            answer = await client.validate(
                inntektsaar=year,
                identifier=orgnr,
                payload=request,
                id_porten_token=auth.id_porten_token,
            )
        result = envelope.parse_validation(answer.content)
    except (
        skattemelding_integration.SkatteetatenError,
        MaskinportenError,
        envelope.EnvelopeError,
    ) as error:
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
        expected_is_enk=False,
    )
    if not result.accepted:
        _log_validation_rejected(
            company_id=fresh_company.id,
            year=year,
            schema_year=schema_year,
            forhaandsfastsetting=early,
            is_enk=False,
            result=result,
        )
    filing = await service.record_validation(
        db,
        company=fresh_company,
        prepared=prepared,
        melding=fetched,
        partsnummer=partsnummer,
        answers=answers,
        nsp_xml=nsp_xml,
        request_xml=request,
        validation_xml=answer.content,
        result=result,
        user_id=fresh_user.id,
        forhaandsfastsetting=early,
        schema_year=schema_year,
        forhaandsfastsetting_format=assessment.format_type,
    )
    return _filing_response(filing)


@router.get(
    "/companies/{company_id}/skattemelding/{year}/validering-jobb/{job_id}",
    openapi_extra=KEY_READ,
)
async def get_validation_job(
    year: Annotated[int, Path(ge=2000, le=2100)],
    job_id: Annotated[str, Path(min_length=1, max_length=128)],
    context: CurrentCompany,
    db: DbSession,
) -> AsyncValidationJobResponse:
    """Read the stored status of an asynchronous Skatteetaten validation job.

    Strictly read-only against Myntos's database: makes zero external calls to
    Skatteetaten and writes nothing. To fetch fresh status from Skatteetaten
    while a job is still pending, call
    ``POST /companies/{company_id}/skattemelding/{year}/validering-jobb/{job_id}/oppdater``.

    Refusals: 404 ``skattemelding_validation_job_not_found``. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company = context.company
    er_enk = service.is_enk(company)
    job = await service.get_validation_job(db, company=company, year=year, job_id=job_id)
    filing = (
        await service.get_filing(db, company, job.filing_id)
        if job.status == "completed" and job.filing_id is not None
        else None
    )
    return _async_job_response(job, filing=filing, is_enk=er_enk)


@router.post(
    "/companies/{company_id}/skattemelding/{year}/validering-jobb/{job_id}/oppdater",
    openapi_extra=key_send(
        "sjekke status på asynkron kontroll av skattemeldingen",
        id_porten=True,
        id_porten_purpose="skattemelding",
    ),
)
async def poll_validation_job(
    year: Annotated[int, Path(ge=2000, le=2100)],
    job_id: Annotated[str, Path(min_length=1, max_length=128)],
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> AsyncValidationJobResponse:
    """Poll Skatteetaten for an asynchronous validation job (>10 MB skattemelding envelope).

    When ``POST /companies/{company_id}/skattemelding/kontroll`` builds an
    envelope larger than Skatteetaten's synchronous limit (default 10 MB), it
    starts an asynchronous validation job and returns HTTP 202 with ``job_id``
    and ``poll_url``. Call this ``POST`` route to query Skatteetaten and
    persist the updated job status or completed ``filing``. To read the last
    stored status without calling Skatteetaten, use
    ``GET /companies/{company_id}/skattemelding/{year}/validering-jobb/{job_id}``.

    Needs ``ledger:write`` and either an active ID-porten login
    (``purpose="skattemelding"``) or, for AS companies, an approved Altinn 3
    systembruker covering ``app_skd_formueinntekt-skattemelding-v2``.

    Refusals: 404 ``skattemelding_validation_job_not_found``; 409 without a
    code when the ID-porten login is missing or expired (and no AS systembruker
    is approved); 502 when Skatteetaten does not answer or returns unreadable
    XML; 503 when not configured.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    company = context.company
    require_non_test_company(company, feature="Kontroll av skattemelding hos Skatteetaten")
    er_enk = service.is_enk(company)
    job = await service.get_validation_job(db, company=company, year=year, job_id=job_id)
    if job.status == "completed" and job.filing_id is not None:
        filing = await service.get_filing(db, company, job.filing_id)
        return _async_job_response(job, filing=filing, is_enk=er_enk)
    if job.status == "failed":
        return _async_job_response(job, is_enk=er_enk)

    client = _call_client()
    auth = await _resolve_read_or_validate_auth(db, company, user, missing=_NO_LOGIN)
    company_id = company.id
    membership_id = context.membership.id
    user_id = user.id
    session_id = context.session.id if context.session is not None else None
    agent_key_id = context.agent_key.id if context.agent_key is not None else None
    job_id_str = job.job_id
    await release_db_before_io(db)
    try:
        if auth.systemuser_org is not None:
            remote = await client.validate_async_status(
                job_id=job_id_str,
                id_porten_token=auth.id_porten_token,
                systemuser_org=auth.systemuser_org,
                external_ref=auth.external_ref,
            )
        else:
            remote = await client.validate_async_status(
                job_id=job_id_str,
                id_porten_token=auth.id_porten_token,
            )
    except (skattemelding_integration.SkatteetatenError, MaskinportenError) as error:
        _log_remote_error("async validation poll", company_id, error)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(
                "Skatteetaten svarte ikke på statusforespørsel for asynkron kontroll. "
                "Prøv igjen om litt."
            ),
        ) from error

    # Serialize /oppdater polls under canonical User -> Company -> ValidationJob FOR NO KEY UPDATE.
    fresh_company, _, _ = await lock_company_for_skattemelding_write(
        db,
        company_id=company_id,
        membership_id=membership_id,
        user_id=user_id,
        session_id=session_id,
        agent_key_id=agent_key_id,
        feature=_CHECK_FEATURE,
        expected_is_enk=er_enk,
    )
    locked_job = await db.scalar(
        select(SkattemeldingValidationJob)
        .where(
            SkattemeldingValidationJob.company_id == fresh_company.id,
            SkattemeldingValidationJob.year == year,
            SkattemeldingValidationJob.job_id == job_id_str,
        )
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if locked_job is None:
        raise SkattemeldingValidationJobNotFoundError("finner ikke den asynkrone valideringsjobben")
    job = locked_job
    if job.status == "completed" and job.filing_id is not None:
        filing = await service.get_filing(db, fresh_company, job.filing_id)
        return _async_job_response(job, filing=filing, is_enk=er_enk)
    if job.status == "failed":
        return _async_job_response(job, is_enk=er_enk)

    if remote.status == "failed":
        logger.error(
            "Skatteetaten async skattemelding validation job failed for company %s year %s "
            "(job=%s)",
            fresh_company.id,
            year,
            job_id_str,
        )
        job.status = "failed"
        job.error = _redact_text(remote.error or "asynkron validering feilet hos Skatteetaten")[
            :1000
        ]
        job.updated_at = utc_now()
        await db.flush()
        return _async_job_response(job, is_enk=er_enk)

    if remote.status == "completed":
        if remote.result is None:
            logger.error("company %s: async validation job completed without XML", fresh_company.id)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Skatteetaten returnerte et uleselig valideringsresultat.",
            )
        try:
            parsed = envelope.parse_validation(remote.result.content)
        except envelope.EnvelopeError as error:
            logger.exception("company %s: unreadable async validation XML", fresh_company.id)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Skatteetaten returnerte et uleselig valideringsresultat.",
            ) from error
        if not parsed.accepted:
            _log_validation_rejected(
                company_id=fresh_company.id,
                year=job.year,
                schema_year=service.schema_year_from(job.answers or {}, default=job.year),
                forhaandsfastsetting=job.forhaandsfastsetting,
                is_enk=er_enk,
                result=parsed,
            )
        filing = await service.record_validation_from_job(
            db, job=job, validation_xml=remote.result.content, result=parsed
        )
        return _async_job_response(job, filing=filing, is_enk=er_enk)

    job.status = remote.status.replace("\x00", "")[:32]
    job.updated_at = utc_now()
    await db.flush()
    return _async_job_response(job, is_enk=er_enk)

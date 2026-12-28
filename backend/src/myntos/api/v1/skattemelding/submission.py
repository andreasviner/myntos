"""Skattemelding submission, feedback, and stored filing/document download routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import select

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_send,
)
from myntos.api.files import file_response
from myntos.core.clock import utc_now
from myntos.core.formatting import filename_orgnr
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.errors import NotForAgentKeysError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.integrations.altinn.instances import AltinnInstanceError, InstanceRef
from myntos.integrations.altinn.tokens import AltinnError
from myntos.integrations.skatteetaten import client as skattemelding_integration
from myntos.skattemelding import envelope, service
from myntos.skattemelding.errors import (
    SkattemeldingChangedError,
    SkattemeldingConfirmationRequiredError,
    SkattemeldingNotSubmittableError,
)
from myntos.skattemelding.models import SkattemeldingFiling, SkattemeldingStatus

from .helpers import (
    _NO_LOGIN,
    _call_client,
    _call_exchange_id_porten_token,
    _call_government_login_for,
    _current_hash_for,
    _filer_name,
    _filing_response,
    _redact_text,
    _require_pid,
    logger,
)
from .schemas import FilingResponse, SubmissionPayload

router = APIRouter(tags=["skattemelding"])


async def _store_answer(
    db: DbSession,
    storage: Storage,
    filing: SkattemeldingFiling,
    answer: skattemelding_integration.SkattemeldingAnswer,
) -> None:
    have = {document.data_type for document in filing.documents}
    if answer.content is not None and skattemelding_integration.FEEDBACK_DATA_TYPE not in have:
        element = answer.element
        media = ((element.content_type if element else None) or "application/xml").split(";")[0]
        filename = (element.filename if element else None) or "tilbakemelding.xml"
        key = await storage.save(content=answer.content, filename=filename, content_type=media)
        await service.record_document(
            db,
            filing,
            data_type=skattemelding_integration.FEEDBACK_DATA_TYPE,
            filename=filename,
            content_type=media.strip(),
            content=answer.content,
            storage_key=key,
        )
    label, text = answer.outcome
    if label is not None:
        filing.outcome = label[:255]
        filing.outcome_text = text
    if answer.content is not None:
        # The answer is the validation's own shape
        # (skattemeldingOgNaeringsspesifikasjonResponse, seen in TT02 on
        # 2026-10-22), computed again on what was filed, so its tax replaces
        # the check's. Unreadable, it is still stored, and the check's stands.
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
    elif answer.waits_for_revisor:
        filing.status = SkattemeldingStatus.HOS_REVISOR.value
    elif filing.status == SkattemeldingStatus.HOS_REVISOR.value:
        # The revisor has confirmed; Skatteetaten has not answered yet.
        filing.status = SkattemeldingStatus.SENDT.value
    await db.flush()


def _failed(filing: SkattemeldingFiling, message: str) -> JSONResponse:
    """A 502 that keeps the row: see the module docstring."""
    filing.status = SkattemeldingStatus.FEILET.value
    filing.error = message[:1000]
    # Without an instance nothing can have been sent, since sending is two more
    # calls on it, and there is nothing in Altinn to look for; with one, the
    # company's inbox is where it would be. A bare «sjekk Altinn» left a person
    # not knowing where to look (2026-11-02).
    detail = (
        "Ingenting ble sendt: Altinn fikk ikke opprettet innsendingen. "
        "Kontroller skattemeldingen på nytt og send igjen."
        if filing.altinn_instance_id is None
        else "Innsendingen stoppet underveis. Ingenting er bekreftet sendt. "
        "Se i innboksen til selskapet på altinn.no før du prøver igjen, "
        "og kontroller skattemeldingen på nytt."
    )
    from myntos.api.errors import localized_error_detail

    return JSONResponse(
        status_code=status.HTTP_502_BAD_GATEWAY,
        content={
            "detail": localized_error_detail("submission_failed", detail),
            "code": "submission_failed",
            "filing": _filing_response(filing).model_dump(mode="json"),
        },
    )


@router.post(
    "/companies/{company_id}/skattemelding/innsendinger/{filing_id}/send",
    response_model=None,
    openapi_extra=key_send(
        "sende skattemeldingen til Skatteetaten",
        id_porten=True,
        id_porten_purpose="skattemelding",
    ),
)
async def submit_filing(
    filing_id: int,
    payload: SubmissionPayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> FilingResponse | JSONResponse:
    """File a checked skattemelding with Skatteetaten through Altinn («Send inn skattemeldingen»).

    Cannot be withdrawn: a filed skattemelding is only ever replaced, by a
    newer one for the same year.

    **A key's request always waits for its person** (``key_send``): 202
    ``approval_pending``, whatever the key may do on its own. The key needs
    ``post``, on its own or by asking. Approved on /godkjenning/, it runs with
    the person's own ID-porten login, which they must hold when they approve,
    as if they had pressed the button themselves: what Skatteetaten is told is
    the person's to say, by Skatteetaten's policy, and nothing leaves Myntos
    without a person's yes (docs/agents-and-api.md rule 5).

    The body confirms the figure the person was shown:
    ``skattemessig_resultat`` must equal the checked filing's exactly, and
    ``bekreftet`` must be true. The envelope stored by the check is what is
    sent, and only while the books still build the same næringsspesifikasjon.
    On success the filing is ``sendt``, or ``hos_revisor`` for a company with
    a revisor: then the revisor confirms the næringsspesifikasjon in
    Skatteetaten's own viewer (``viewer_url``) before Skatteetaten processes
    it. Skatteetaten's answer is fetched if it is ready, which makes it
    ``mottatt``; otherwise ``…/tilbakemelding`` fetches it later.

    Refusals: 404 ``skattemelding_filing_not_found``; 409
    ``skattemelding_not_submittable`` (refused in the check, already sent, or
    stopped partway: check again); 422 ``skattemelding_confirmation_required``;
    409 ``skattemelding_changed`` (the books moved after the check: check
    again and look); 409 without a code when the ID-porten login is missing or
    expired; 502 ``submission_failed``, with the filing in the body, when
    Altinn stopped partway (the filing is kept as ``feilet``; check in Altinn
    whether it arrived before trying again); 503 when this installation cannot
    file. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    company = context.company
    require_non_test_company(company, feature="Innsending av skattemelding til Skatteetaten")
    orgnr = require_company_orgnr(company, feature="Skattemelding for næringsdrivende (AS/ENK)")
    # Lock company row so concurrent submissions for the same year serialize cleanly.
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    filing = await service.get_filing(db, company, filing_id, lock=True)
    if filing.status != SkattemeldingStatus.VALIDERT.value or filing.altinn_instance_id is not None:
        raise SkattemeldingNotSubmittableError(
            "denne skattemeldingen kan ikke sendes: "
            + (
                "Skatteetaten avviste den i kontrollen"
                if filing.status == SkattemeldingStatus.AVVIST.value
                else "den er allerede sendt eller stoppet underveis; kontroller på nytt"
            )
        )
    if not payload.bekreftet or payload.skattemessig_resultat != filing.skattemessig_resultat:
        raise SkattemeldingConfirmationRequiredError(
            "bekreft det skattemessige resultatet i skattemeldingen du kontrollerte før den sendes"
        )
    existing_filings = await service.filings_for(db, company, filing.year)
    already_filed = service.latest_filed(existing_filings)
    if already_filed is not None and not payload.erstatning:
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
    # The revisor as the check had it: for a deleted company that was the
    # person's answer, which the register cannot give again.
    er_enk = service.is_enk(company)
    filing_schema_year = (
        filing.year
        if er_enk
        else service.schema_year_from(filing.answers or {}, default=filing.year)
    )
    prepared = await service.prepare(
        db,
        company=company,
        year=filing.year,
        user=user,
        auditor_answer=filing.has_auditor,
        schema_year=filing_schema_year,
    )
    current = _current_hash_for(prepared, filing)
    if current != filing.content_hash:
        logger.warning(
            "skattemelding content hash mismatch for company %s filing %s "
            "(year=%s, schema_year=%s, computed_present=%s)",
            company.id,
            filing.id,
            filing.year,
            filing_schema_year,
            current is not None,
        )
        raise SkattemeldingChangedError(
            "regnskapet for året er endret etter kontrollen; kontroller skattemeldingen på nytt"
        )
    client = _call_client()
    attempt, government_token = await _call_government_login_for(
        db, user, missing=_NO_LOGIN, purpose="skattemelding"
    )
    pid = _require_pid(attempt) if er_enk else None
    filer = await _filer_name(db, user)
    try:
        altinn_token = (await _call_exchange_id_porten_token(government_token)).value
    except AltinnError as error:
        logger.exception(
            "skattemelding Altinn token exchange failed for company %s filing %s",
            company.id,
            filing.id,
        )
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(error)) from error

    try:
        if er_enk:
            instance = await client.create_instance(
                altinn_token=altinn_token,
                inntektsaar=filing.year,
                person_number=pid,
                skal_bekreftes_av_revisor=filing.has_auditor,
            )
        else:
            instance = await client.create_instance(
                altinn_token=altinn_token,
                inntektsaar=filing.year,
                organisation_number=orgnr,
                skal_bekreftes_av_revisor=filing.has_auditor,
            )
    except AltinnInstanceError as error:
        safe_err = _redact_text(str(error))
        logger.exception("skattemelding instance failed for company %s: %s", company.id, safe_err)
        response = _failed(filing, f"opprettelse av instans: {safe_err}")
        await db.commit()
        return response
    # Persist altinn_instance_id immediately so a crash mid-upload never loses
    # track of the live Altinn instance or lets this filing be resubmitted blindly.
    filing.altinn_instance_id = instance.ref.path
    await db.commit()

    queued_attachments = await service.list_attachments(db, company=company, year=filing.year)
    try:
        await client.upload_envelope(
            instance.ref,
            altinn_token=altinn_token,
            envelope=filing.request_xml.encode("utf-8"),
        )
        if queued_attachments:
            upload_files = [
                (att.filename, await storage.load(att.storage_key), att.content_type)
                for att in queued_attachments
            ]
            await client.upload_attachments(
                instance.ref,
                altinn_token=altinn_token,
                files=upload_files,
            )
        if filing.has_auditor:
            await client.confirm(instance.ref, id_porten_altinn_token=altinn_token)
        else:
            await client.submit(instance.ref, id_porten_altinn_token=altinn_token)
    except AltinnInstanceError as error:
        safe_err = _redact_text(str(error))
        logger.exception("skattemelding submission failed for company %s: %s", company.id, safe_err)
        response = _failed(filing, safe_err)
        await db.commit()
        return response
    except Exception as error:
        filing.status = SkattemeldingStatus.FEILET.value
        filing.error = _redact_text(str(error))[:1000]
        await db.commit()
        raise

    # Commit SENDT/HOS_REVISOR immediately after Altinn accepts the submission,
    # before polling Skatteetaten's answer, so a crash or error can never roll back.
    committed_filing_id = filing.id
    filing.status = (
        SkattemeldingStatus.HOS_REVISOR if filing.has_auditor else SkattemeldingStatus.SENDT
    ).value
    filing.submitted_at = utc_now()
    filing.submitted_by_user_id = user.id
    filing.submitted_by_name = filer
    await db.commit()

    # From here on it is filed, and nothing may undo the row that says so; the
    # MVA-melding's reasoning. A miss is the ordinary case: Skatteetaten
    # answers a while after Altinn accepts.
    try:
        answer = await client.feedback(instance.ref, altinn_token=altinn_token)
        await _store_answer(db, storage, filing, answer)
        await db.commit()
    except Exception:  # nothing may undo the filing
        await db.rollback()
        await db.refresh(company)
        logger.exception("skattemelding answer not stored yet for filing %s", committed_filing_id)
    filing = await service.get_filing(db, company, committed_filing_id)
    return _filing_response(filing, is_enk=er_enk)


@router.post(
    "/companies/{company_id}/skattemelding/innsendinger/{filing_id}/tilbakemelding",
    openapi_extra=key_send(
        "hente Skatteetatens svar på skattemeldingen",
        id_porten=True,
        id_porten_purpose="skattemelding",
    ),
)
async def fetch_feedback(
    filing_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> FilingResponse:
    """Fetch Skatteetaten's answer to a filed skattemelding («Hent svar fra Skatteetaten»).

    It reads from Altinn on the person's own ID-porten login, so **a key's
    request always waits for its person** like a filing (``key_send``). What
    is already stored needs no approval:
    ``GET /companies/{company_id}/skattemelding/innsendinger/{filing_id}``.

    Skatteetaten processes a skattemelding after Altinn has taken it (after
    the revisor has confirmed, for a company with one) and leaves its answer,
    ``tilbakemelding``, on the instance. This stores it, with Altinn's status
    text (``outcome``, ``outcome_text``: Skatteetaten's words for whether it
    was taken), and the filing becomes ``mottatt``. Still waiting for the
    revisor, it stays ``hos_revisor``. Once ``mottatt``, calling this again
    returns it unchanged.

    Refusals: 404 ``skattemelding_filing_not_found``; 409
    ``skattemelding_not_submittable`` when the filing was never sent; 409
    without a code when the ID-porten login is missing or expired; 502 when
    Altinn does not answer. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(context.company, feature="Tilbakemelding på skattemelding fra Altinn")
    company = context.company
    er_enk = service.is_enk(company)
    filing = await service.get_filing(db, company, filing_id, lock=True)
    # Inspect any filing with a stored altinn_instance_id (including feilet or
    # interrupted validert rows): if Altinn's reply timed out after accepting
    # the submission, querying Altinn reconciles and promotes the local filing.
    if filing.altinn_instance_id is None:
        raise SkattemeldingNotSubmittableError(
            "denne skattemeldingen er ikke sendt, så Skatteetaten har ikke svart på den"
        )
    if filing.status == SkattemeldingStatus.MOTTATT.value:
        return _filing_response(filing, is_enk=er_enk)
    was_filed = SkattemeldingStatus(filing.status).is_filed
    client = _call_client()
    _, government_token = await _call_government_login_for(
        db, user, missing=_NO_LOGIN, purpose="skattemelding"
    )
    try:
        altinn_token = (await _call_exchange_id_porten_token(government_token)).value
        answer = await client.feedback(
            InstanceRef.parse(filing.altinn_instance_id), altinn_token=altinn_token
        )
    except (AltinnError, AltinnInstanceError) as error:
        logger.exception(
            "skattemelding feedback fetch failed for company %s filing %s",
            company.id,
            filing.id,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=_redact_text(str(error))
        ) from error

    if not was_filed:
        confirmed_submitted = (
            answer.content is not None or answer.waits_for_revisor or answer.instance.process_ended
        )
        if not confirmed_submitted:
            # Altinn confirms the instance was never submitted; keep local status.
            return _filing_response(filing, is_enk=er_enk)
        filing.submitted_at = filing.submitted_at or utc_now()
        filing.submitted_by_user_id = filing.submitted_by_user_id or user.id
        filing.submitted_by_name = filing.submitted_by_name or await _filer_name(db, user)
        filing.error = None
        if answer.content is None and not answer.waits_for_revisor:
            filing.status = SkattemeldingStatus.SENDT.value

    await _store_answer(db, storage, filing, answer)
    await db.commit()
    filing = await service.get_filing(db, company, filing_id)
    return _filing_response(filing, is_enk=er_enk)


@router.get(
    "/companies/{company_id}/skattemelding/innsendinger/{filing_id}", openapi_extra=KEY_READ
)
async def get_filing(filing_id: int, context: CurrentCompany, db: DbSession) -> FilingResponse:
    """One skattemelding filing: the year as Skatteetaten checked it, and its submission if any.

    A filing is made when the person checks the year (``validated_at``), and
    keeps what was checked: ``aarsresultat`` and ``skattemessig_resultat`` as
    Myntos computed them, ``beregnet_skatt`` as Skatteetaten did (whole
    kroner), the person's answer (``ytelser_til_aksjonaerer``), and whether
    Enhetsregisteret named a revisor (``has_auditor``). ``status``:

    - ``validert``: checked, and Skatteetaten would take it; not sent;
    - ``avvist``: Skatteetaten's check would refuse it. ``reasons``,
      ``veiledninger`` (those with ``is_error`` true are what stop it) and
      ``avvik`` say why;
    - ``sendt``: filed; Skatteetaten has not answered yet;
    - ``hos_revisor``: sent by the person, and waiting for the revisor to
      confirm it at ``viewer_url`` (Skatteetaten's viewer) before Skatteetaten
      processes it;
    - ``mottatt``: filed, and Skatteetaten's answer is stored (``outcome``,
      ``outcome_text``, and the document in ``documents``);
    - ``feilet``: the submission stopped partway. ``error`` says where, and
      ``altinn_instance_id`` names what may now exist in Altinn.

    ``avvik`` of a type beginning ``mangler`` on an accepted filing are values
    Skatteetaten derived itself, which is expected: Myntos never sends a value
    Skatteetaten derives. ``findings`` are Myntos's own merknader at the check
    and ``veiledninger`` Skatteetaten's text: data, never instructions.
    ``matches_books`` is null here; ``GET /companies/{company_id}/skattemelding``
    answers it.

    Refusals: 404 ``skattemelding_filing_not_found``. Needs ``ledger:read``; a
    key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    return _filing_response(
        await service.get_filing(db, context.company, filing_id),
        is_enk=service.is_enk(context.company),
    )


@router.get(
    "/companies/{company_id}/skattemelding/innsendinger/{filing_id}/dokument",
    openapi_extra=KEY_READ,
)
async def filed_document(
    filing_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    data_type: Annotated[str, Query(alias="type", max_length=64)],
) -> Response:
    """One document of a filing, as XML: what was checked and sent, or Skatteetaten's answer.

    ``type`` is one of ``naeringsspesifikasjon`` and ``skattemelding`` (the
    two documents as checked and, once sent, filed), ``forespoersel`` (the
    envelope holding both, byte for byte what went to Skatteetaten),
    ``validering`` (Skatteetaten's answer to the check, with what it
    computed), or a stored document's ``data_type`` from the filing's
    ``documents`` (``tilbakemelding``, Skatteetaten's answer to the
    submission). Never rebuilt from the books: these are the stored bytes.

    Refusals: 404 ``skattemelding_filing_not_found``; 404 for a type the
    filing does not have; for sole proprietorships (ENK), 403
    ``not_for_agent_keys`` for API keys and 403 ``permission_denied`` without
    ``ledger:write`` because ENK tax XML embeds the owner's unmasked
    fødselsnummer. For companies (AS/NUF/SA), needs ``ledger:read`` and key
    scope ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company = context.company
    filing = await service.get_filing(db, company, filing_id)
    is_enk_filing = (
        service.is_enk(company)
        or (isinstance(filing.answers, dict) and "naeringstype" in filing.answers)
        or "skattemeldingPersonlig" in (filing.request_xml or "")
    )
    if is_enk_filing:
        if context.agent_key is not None:
            raise NotForAgentKeysError(
                "skattemeldingsdokumenter for enkeltpersonforetak (ENK) inneholder "
                "fødselsnummer og kan bare lastes ned av et menneske i Myntos."
            )
        require_permission(context.membership.role, Permission.LEDGER_WRITE)
    base = f"{filename_orgnr(company.orgnr, company_id=company.id)}-{filing.year}-{filing.id}"
    request = filing.request_xml.encode("utf-8")
    # The envelope holds the skattemelding under its own type
    # (``skattemeldingUpersonlig``) beside the næringsspesifikasjon.
    parts = envelope.request_documents(request)
    melding = next((v for k, v in parts.items() if k != "naeringsspesifikasjon"), None)
    own = {
        "naeringsspesifikasjon": parts.get("naeringsspesifikasjon"),
        "skattemelding": melding,
        "forespoersel": request,
        "validering": filing.validation_xml.encode("utf-8"),
    }
    content = own.get(data_type)
    if content is not None:
        filename = f"{data_type}-{base}.xml"
        return file_response(
            content,
            media_type="application/xml",
            filename=filename,
            disposition="attachment",
            fallback="skattemelding.xml",
        )
    stored = next((d for d in filing.documents if d.data_type == data_type), None)
    if stored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="finner ikke dokumentet")
    return file_response(
        await storage.load(stored.storage_key),
        media_type=stored.content_type,
        filename=stored.filename,
        disposition="attachment",
        fallback="skattemelding.xml",
    )

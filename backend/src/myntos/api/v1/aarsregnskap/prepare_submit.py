"""Årsregnskap Altinn 3 prepare (systembruker) and direct ID-porten send routes."""

from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from myntos.aarsregnskap import pdf as aarsregnskap_pdf
from myntos.aarsregnskap import service as aarsregnskap_service
from myntos.aarsregnskap import xmlwriter
from myntos.aarsregnskap.errors import AarsregnskapSubmissionNotAvailableError
from myntos.aarsregnskap.models import AarsregnskapFilingStatus
from myntos.api.deps import (
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_send,
)
from myntos.api.v1.systembruker import is_systemuser_available
from myntos.auth.maskinporten.client import MaskinportenError
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.altinn.errors import SystemUserNotApprovedError
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.integrations.aarsregnskap import (
    AarsregnskapClientError,
    has_blocking_validation_errors,
)
from myntos.integrations.altinn import systemregister
from myntos.integrations.altinn.tokens import AltinnError

from .helpers import (
    _call_client_for,
    _call_exchange_id_porten_token,
    _call_government_login_for,
    _call_machine_tokens,
    _call_today_norway,
    _filing_resp,
    _finding_dict,
    _require_app_url,
    _require_ready_and_confirmed,
    logger,
)
from .schemas import AarsregnskapFilingResponse, PreparePayload, SendWithIdPortenPayload

router = APIRouter(tags=["aarsregnskap"])


@router.post(
    "/companies/{company_id}/aarsregnskap/klargjor",
    openapi_extra=key_send("klargjøre årsregnskapet i Altinn med systembruker"),
    response_model=AarsregnskapFilingResponse,
)
async def prepare_with_systembruker(
    payload: PreparePayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> AarsregnskapFilingResponse | JSONResponse:
    """Create, fill, validate, and lock the årsregnskap in Altinn 3 via systembruker.

    **A key's request always waits for its person** (``key_send``): 202
    ``approval_pending``. Requires an approved Altinn 3 systembruker covering
    ``app_brg_aarsregnskap-vanlig-202406``.

    Uploads RR-0002 Hovedskjema XML, RR-0002-U Underskjema XML, and (when
    ``legg_ved_pdf`` is true) the rendered annual accounts PDF as ``Vedlegg``,
    runs Brønnøysundregistrene's ``/validate``, and moves the instance to
    ``Signering`` via ``{"action": "confirm"}`` when ``laas`` is true and no
    blocking validation errors were returned. A board member or representative
    then signs and submits using ID-porten (either via ``/signer`` or directly
    in Altinn).

    On remote failure after contacting Altinn, persists a ``feilet`` filing row
    carrying the Altinn instance id and returns 502 instead of rolling back.
    Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(context.company, feature="Innsending av årsregnskap til Altinn")
    orgnr = require_company_orgnr(context.company, feature="Årsregnskap (RR-0002)")
    app_url = _require_app_url()
    settings = get_settings()
    if not is_systemuser_available(settings):
        raise AarsregnskapSubmissionNotAvailableError(
            "Altinn-systembruker er ikke satt opp i denne installasjonen."
        )

    computed = await aarsregnskap_service.build_computed(
        db, context.company, payload.aar, today=_call_today_norway()
    )
    _require_ready_and_confirmed(
        computed,
        bekreftet=payload.bekreftet,
        aarsresultat=payload.aarsresultat,
        sum_eiendeler=payload.sum_eiendeler,
    )

    sys_user = await systemuser_service.approved_for_resource(
        db, context.company, systemregister.AARSREGNSKAP_RESOURCE
    )
    if sys_user is None:
        raise SystemUserNotApprovedError(
            "Selskapet har ingen godkjent Altinn-systembruker med tilgang til årsregnskap "
            "(app_brg_aarsregnskap-vanlig-202406). Godkjenn systembruker under Innstillinger "
            "eller bruk ID-porten-innsending i stedet."
        )

    hoved_xml = xmlwriter.render_hovedskjema(context.company, computed)
    under_xml = xmlwriter.render_underskjema(computed)
    pdf_bytes = (
        aarsregnskap_pdf.render_aarsregnskap_pdf(context.company, computed)
        if payload.legg_ved_pdf
        else None
    )
    attachments = (
        [(f"aarsregnskap-{payload.aar}.pdf", pdf_bytes, "application/pdf")]
        if pdf_bytes is not None
        else None
    )
    findings_json = [_finding_dict(f) for f in computed.findings]

    try:
        altinn_token = await _call_machine_tokens().get_token(
            systemuser_org=orgnr,
            external_ref=sys_user.external_ref,
        )
        prepared = await _call_client_for(app_url).prepare_and_lock(
            organisation_number=orgnr,
            hovedskjema_xml=hoved_xml,
            underskjema_xml=under_xml,
            token=altinn_token,
            attachments=attachments,
            lock=payload.laas,
        )
    except (AarsregnskapClientError, AltinnError, MaskinportenError) as err:
        logger.exception(
            "Årsregnskap systembruker prepare failed for company %s", context.company.id
        )
        instance_id = err.instance_id if isinstance(err, AarsregnskapClientError) else None
        hoved_id = err.hovedskjema_data_id if isinstance(err, AarsregnskapClientError) else None
        under_id = err.underskjema_data_id if isinstance(err, AarsregnskapClientError) else None
        portal_url = err.portal_url if isinstance(err, AarsregnskapClientError) else None
        val_issues = err.validation_issues if isinstance(err, AarsregnskapClientError) else []
        failed = await aarsregnskap_service.create_filing(
            db,
            company=context.company,
            year=payload.aar,
            status=AarsregnskapFilingStatus.FEILET.value,
            auth_method="systembruker",
            altinn_instance_id=instance_id,
            hovedskjema_data_id=hoved_id,
            underskjema_data_id=under_id,
            altinn_portal_url=portal_url,
            content_hash=computed.content_hash,
            aarsresultat=Decimal(computed.aarsresultat),
            sum_eiendeler=Decimal(computed.sum_eiendeler),
            sum_egenkapital=Decimal(computed.sum_egenkapital),
            fastsettelsedato=computed.draft.approval_date,
            bekreftende_representant=computed.draft.confirming_representative,
            hovedskjema_xml=hoved_xml,
            underskjema_xml=under_xml,
            validation_issues=val_issues,
            findings=findings_json,
            created_by_user_id=user.id,
            error=str(err),
        )
        from myntos.core.error_messages_en import translate_error_detail
        from myntos.core.i18n import current_language

        return JSONResponse(
            status_code=502,
            content={
                "detail": translate_error_detail(
                    "aarsregnskap_remote",
                    (
                        "Klarte ikke å klargjøre årsregnskapet i Altinn. "
                        "Kontroller feilen og prøv igjen."
                    ),
                    language=current_language(),
                ),
                "code": "aarsregnskap_remote",
                "filing_id": failed.id,
                "altinn_instance_id": failed.altinn_instance_id,
            },
        )

    now = utc_now()
    filing_status = (
        AarsregnskapFilingStatus.LAAST.value
        if prepared.locked
        else AarsregnskapFilingStatus.KLARGJORT.value
    )
    filing = await aarsregnskap_service.create_filing(
        db,
        company=context.company,
        year=payload.aar,
        status=filing_status,
        auth_method="systembruker",
        altinn_instance_id=prepared.ref.path,
        hovedskjema_data_id=prepared.hovedskjema_data_id,
        underskjema_data_id=prepared.underskjema_data_id,
        altinn_portal_url=prepared.portal_url,
        content_hash=computed.content_hash,
        aarsresultat=Decimal(computed.aarsresultat),
        sum_eiendeler=Decimal(computed.sum_eiendeler),
        sum_egenkapital=Decimal(computed.sum_egenkapital),
        fastsettelsedato=computed.draft.approval_date,
        bekreftende_representant=computed.draft.confirming_representative,
        hovedskjema_xml=hoved_xml,
        underskjema_xml=under_xml,
        validation_issues=prepared.validation_issues,
        findings=findings_json,
        created_by_user_id=user.id,
        locked_at=now if prepared.locked else None,
    )
    await aarsregnskap_service.archive_document(
        db,
        storage,
        company=context.company,
        filing=filing,
        document_type="hovedskjema",
        filename=f"aarsregnskap-{payload.aar}-hovedskjema.xml",
        content_type="application/xml",
        content=hoved_xml.encode("utf-8"),
        external_document_id=prepared.hovedskjema_data_id,
    )
    await aarsregnskap_service.archive_document(
        db,
        storage,
        company=context.company,
        filing=filing,
        document_type="underskjema",
        filename=f"aarsregnskap-{payload.aar}-selskapsregnskap.xml",
        content_type="application/xml",
        content=under_xml.encode("utf-8"),
        external_document_id=prepared.underskjema_data_id,
    )
    if pdf_bytes is not None:
        await aarsregnskap_service.archive_document(
            db,
            storage,
            company=context.company,
            filing=filing,
            document_type="vedlegg_pdf",
            filename=f"aarsregnskap-{payload.aar}.pdf",
            content_type="application/pdf",
            content=pdf_bytes,
        )
    filing = await aarsregnskap_service.get_filing(db, context.company, filing.id)
    return _filing_resp(filing, current_hash=computed.content_hash)


@router.post(
    "/companies/{company_id}/aarsregnskap/send",
    openapi_extra=key_send(
        "klargjøre og sende årsregnskapet i Altinn med ID-porten",
        id_porten=True,
        id_porten_purpose="aarsregnskap",
    ),
    response_model=AarsregnskapFilingResponse,
)
async def prepare_or_submit_with_idporten(
    payload: SendWithIdPortenPayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> AarsregnskapFilingResponse | JSONResponse:
    """Create, fill, validate, lock, and optionally sign the årsregnskap via ID-porten.

    **A key's request always waits for its person** (``key_send``,
    ``id_porten=True``): 202 ``approval_pending``. Use this route when the
    company does not have an approved Altinn 3 systembruker, or when a board
    member wants to prepare and sign in a single ID-porten session
    (``signer_direkte=true``).

    On remote failure, persists a ``feilet`` filing row with any created
    ``altinn_instance_id`` and returns 502 instead of rolling back. Needs
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(context.company, feature="Innsending av årsregnskap til Altinn")
    orgnr = require_company_orgnr(context.company, feature="Årsregnskap (RR-0002)")
    app_url = _require_app_url()
    computed = await aarsregnskap_service.build_computed(
        db, context.company, payload.aar, today=_call_today_norway()
    )
    _require_ready_and_confirmed(
        computed,
        bekreftet=payload.bekreftet,
        aarsresultat=payload.aarsresultat,
        sum_eiendeler=payload.sum_eiendeler,
    )

    _, id_porten_token = await _call_government_login_for(
        db,
        user,
        missing="Logg inn med ID-porten for å sende årsregnskapet til Altinn.",
        purpose="aarsregnskap",
    )

    hoved_xml = xmlwriter.render_hovedskjema(context.company, computed)
    under_xml = xmlwriter.render_underskjema(computed)
    pdf_bytes = (
        aarsregnskap_pdf.render_aarsregnskap_pdf(context.company, computed)
        if payload.legg_ved_pdf
        else None
    )
    attachments = (
        [(f"aarsregnskap-{payload.aar}.pdf", pdf_bytes, "application/pdf")]
        if pdf_bytes is not None
        else None
    )
    findings_json = [_finding_dict(f) for f in computed.findings]
    client = _call_client_for(app_url)

    try:
        altinn_token = (await _call_exchange_id_porten_token(id_porten_token)).value
        prepared = await client.prepare_and_lock(
            organisation_number=orgnr,
            hovedskjema_xml=hoved_xml,
            underskjema_xml=under_xml,
            token=altinn_token,
            attachments=attachments,
            lock=payload.laas or payload.signer_direkte,
        )
        signed_result = None
        if (
            payload.signer_direkte
            and prepared.locked
            and not has_blocking_validation_errors(prepared.validation_issues)
        ):
            signed_result = await client.sign_and_submit(
                prepared.ref, id_porten_altinn_token=altinn_token
            )
    except (AarsregnskapClientError, AltinnError) as err:
        logger.exception("Årsregnskap ID-porten send failed for company %s", context.company.id)
        instance_id = err.instance_id if isinstance(err, AarsregnskapClientError) else None
        hoved_id = err.hovedskjema_data_id if isinstance(err, AarsregnskapClientError) else None
        under_id = err.underskjema_data_id if isinstance(err, AarsregnskapClientError) else None
        portal_url = err.portal_url if isinstance(err, AarsregnskapClientError) else None
        val_issues = err.validation_issues if isinstance(err, AarsregnskapClientError) else []
        failed = await aarsregnskap_service.create_filing(
            db,
            company=context.company,
            year=payload.aar,
            status=AarsregnskapFilingStatus.FEILET.value,
            auth_method="id_porten",
            altinn_instance_id=instance_id,
            hovedskjema_data_id=hoved_id,
            underskjema_data_id=under_id,
            altinn_portal_url=portal_url,
            content_hash=computed.content_hash,
            aarsresultat=Decimal(computed.aarsresultat),
            sum_eiendeler=Decimal(computed.sum_eiendeler),
            sum_egenkapital=Decimal(computed.sum_egenkapital),
            fastsettelsedato=computed.draft.approval_date,
            bekreftende_representant=computed.draft.confirming_representative,
            hovedskjema_xml=hoved_xml,
            underskjema_xml=under_xml,
            validation_issues=val_issues,
            findings=findings_json,
            created_by_user_id=user.id,
            error=str(err),
        )
        from myntos.core.error_messages_en import translate_error_detail
        from myntos.core.i18n import current_language

        return JSONResponse(
            status_code=502,
            content={
                "detail": translate_error_detail(
                    "aarsregnskap_remote",
                    (
                        "Klarte ikke å sende årsregnskapet til Altinn. "
                        "Kontroller feilen og prøv igjen."
                    ),
                    language=current_language(),
                ),
                "code": "aarsregnskap_remote",
                "filing_id": failed.id,
                "altinn_instance_id": failed.altinn_instance_id,
            },
        )

    now = utc_now()
    if signed_result is not None:
        has_receipt = any(a.document_type == "kvittering_pdf" for a in signed_result.artifacts)
        filing_status = (
            AarsregnskapFilingStatus.MOTTATT.value
            if has_receipt
            else AarsregnskapFilingStatus.SIGNERT.value
        )
    elif prepared.locked:
        filing_status = AarsregnskapFilingStatus.LAAST.value
    else:
        filing_status = AarsregnskapFilingStatus.KLARGJORT.value

    filing = await aarsregnskap_service.create_filing(
        db,
        company=context.company,
        year=payload.aar,
        status=filing_status,
        auth_method="id_porten",
        altinn_instance_id=prepared.ref.path,
        hovedskjema_data_id=prepared.hovedskjema_data_id,
        underskjema_data_id=prepared.underskjema_data_id,
        altinn_portal_url=prepared.portal_url,
        content_hash=computed.content_hash,
        aarsresultat=Decimal(computed.aarsresultat),
        sum_eiendeler=Decimal(computed.sum_eiendeler),
        sum_egenkapital=Decimal(computed.sum_egenkapital),
        fastsettelsedato=computed.draft.approval_date,
        bekreftende_representant=computed.draft.confirming_representative,
        hovedskjema_xml=hoved_xml,
        underskjema_xml=under_xml,
        validation_issues=prepared.validation_issues,
        findings=findings_json,
        created_by_user_id=user.id,
        locked_at=now if prepared.locked else None,
        signed_by_user_id=user.id if signed_result is not None else None,
        signed_by_name=user.full_name if signed_result is not None else None,
        signed_at=now if signed_result is not None else None,
        receipt_received_at=(
            now
            if signed_result is not None
            and any(a.document_type == "kvittering_pdf" for a in signed_result.artifacts)
            else None
        ),
    )

    await aarsregnskap_service.archive_document(
        db,
        storage,
        company=context.company,
        filing=filing,
        document_type="hovedskjema",
        filename=f"aarsregnskap-{payload.aar}-hovedskjema.xml",
        content_type="application/xml",
        content=hoved_xml.encode("utf-8"),
        external_document_id=prepared.hovedskjema_data_id,
    )
    await aarsregnskap_service.archive_document(
        db,
        storage,
        company=context.company,
        filing=filing,
        document_type="underskjema",
        filename=f"aarsregnskap-{payload.aar}-selskapsregnskap.xml",
        content_type="application/xml",
        content=under_xml.encode("utf-8"),
        external_document_id=prepared.underskjema_data_id,
    )
    if pdf_bytes is not None:
        await aarsregnskap_service.archive_document(
            db,
            storage,
            company=context.company,
            filing=filing,
            document_type="vedlegg_pdf",
            filename=f"aarsregnskap-{payload.aar}.pdf",
            content_type="application/pdf",
            content=pdf_bytes,
        )
    if signed_result is not None:
        for artifact in signed_result.artifacts:
            await aarsregnskap_service.archive_document(
                db,
                storage,
                company=context.company,
                filing=filing,
                document_type=artifact.document_type,
                filename=artifact.filename,
                content_type=artifact.content_type,
                content=artifact.content,
                external_document_id=artifact.external_document_id,
            )

    filing = await aarsregnskap_service.get_filing(db, context.company, filing.id)
    return _filing_resp(filing, current_hash=computed.content_hash)

"""Årsregnskap Altinn 3 signing, status/receipt polling, and archived document routes."""

from __future__ import annotations

from fastapi import APIRouter, Query, Response
from fastapi.responses import JSONResponse

from myntos.aarsregnskap import service as aarsregnskap_service
from myntos.aarsregnskap.errors import (
    AarsregnskapChangedError,
    AarsregnskapConfirmationRequiredError,
    AarsregnskapNotSubmittableError,
    InvalidAarsregnskapDataError,
)
from myntos.aarsregnskap.models import AarsregnskapFilingStatus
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
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.integrations.aarsregnskap import AarsregnskapClientError
from myntos.integrations.altinn.instances import AltinnInstanceError, InstanceRef
from myntos.integrations.altinn.tokens import AltinnError

from .helpers import (
    _call_client_for,
    _call_exchange_id_porten_token,
    _call_government_login_for,
    _call_today_norway,
    _filing_resp,
    _require_app_url,
    logger,
)
from .schemas import AarsregnskapFilingResponse, SignFilingPayload

router = APIRouter(tags=["aarsregnskap"])


@router.post(
    "/companies/{company_id}/aarsregnskap/innsendinger/{aarsregnskap_filing_id}/signer",
    openapi_extra=key_send(
        "signere og sende inn årsregnskapet til Regnskapsregisteret",
        id_porten=True,
        id_porten_purpose="aarsregnskap",
    ),
    response_model=AarsregnskapFilingResponse,
)
async def sign_aarsregnskap_filing(
    aarsregnskap_filing_id: int,
    payload: SignFilingPayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> AarsregnskapFilingResponse | JSONResponse:
    """Sign and auto-submit a prepared årsregnskap in Altinn 3 using ID-porten.

    **A key's request always waits for its person** (``key_send``,
    ``id_porten=True``): 202 ``approval_pending``. Signing in
    ``brg/aarsregnskap-vanlig-202406`` (``{"action": "sign"}``) legally
    attaches the signer's fødselsnummer and immediately submits the annual
    accounts to Regnskapsregisteret.

    Refuses with 404 if the filing does not belong to the company, 409
    ``aarsregnskap_not_submittable`` if the filing is already signed or has no
    Altinn instance id, 409 ``aarsregnskap_changed`` if the books changed since
    preparation (while ``sjekk_endringer`` is true), 422
    ``aarsregnskap_confirmation_required`` if ``bekreftet`` is false, and 502
    (persisting the error on the row) if Altinn rejects the signature. Needs
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(
        context.company, feature="Signering og status for årsregnskap i Altinn"
    )
    filing = await aarsregnskap_service.get_filing(db, context.company, aarsregnskap_filing_id)
    if not payload.bekreftet:
        raise AarsregnskapConfirmationRequiredError(
            "Du må bekrefte signeringen før årsregnskapet sendes til Regnskapsregisteret."
        )
    app_url = _require_app_url()
    if filing.status not in (
        AarsregnskapFilingStatus.LAAST.value,
        AarsregnskapFilingStatus.KLARGJORT.value,
    ):
        raise AarsregnskapNotSubmittableError(
            f"Innsendingen har status «{filing.status}» og kan ikke signeres på nytt."
        )
    if not filing.altinn_instance_id:
        raise AarsregnskapNotSubmittableError(
            "Innsendingen mangler Altinn-instans-ID og kan ikke signeres."
        )

    computed = await aarsregnskap_service.build_computed(
        db, context.company, filing.year, today=_call_today_norway()
    )
    if payload.sjekk_endringer and filing.content_hash != computed.content_hash:
        raise AarsregnskapChangedError(
            "Regnskapet eller notene er endret etter at denne innsendingen ble klargjort. "
            "Klargjør en ny innsending med oppdaterte tall før signering."
        )

    _, id_porten_token = await _call_government_login_for(
        db,
        user,
        missing="Logg inn med ID-porten for å signere og sende inn årsregnskapet.",
        purpose="aarsregnskap",
    )

    try:
        ref = InstanceRef.parse(filing.altinn_instance_id)
        altinn_token = (await _call_exchange_id_porten_token(id_porten_token)).value
        client = _call_client_for(app_url)
        if filing.status == AarsregnskapFilingStatus.KLARGJORT.value:
            # Lock first if instance was left in Utfylling.
            await client._apps.process_next(ref, token=altinn_token, action="confirm")
            filing.locked_at = utc_now()
        result = await client.sign_and_submit(ref, id_porten_altinn_token=altinn_token)
    except (AarsregnskapClientError, AltinnInstanceError, AltinnError) as err:
        logger.exception("Årsregnskap signing failed for filing %s", filing.id)
        filing.status = AarsregnskapFilingStatus.FEILET.value
        filing.error = str(err)[:1000]
        await db.flush()
        from myntos.core.error_messages_en import translate_error_detail
        from myntos.core.i18n import current_language

        return JSONResponse(
            status_code=502,
            content={
                "detail": translate_error_detail(
                    "aarsregnskap_remote",
                    "Signeringen i Altinn feilet. Kontroller rettigheter i Altinn og prøv igjen.",
                    language=current_language(),
                ),
                "code": "aarsregnskap_remote",
                "filing_id": filing.id,
                "altinn_instance_id": filing.altinn_instance_id,
            },
        )

    now = utc_now()
    has_receipt = any(a.document_type == "kvittering_pdf" for a in result.artifacts)
    filing.status = (
        AarsregnskapFilingStatus.MOTTATT.value
        if has_receipt
        else AarsregnskapFilingStatus.SIGNERT.value
    )
    filing.signed_by_user_id = user.id
    filing.signed_by_name = user.full_name
    filing.signed_at = now
    if has_receipt:
        filing.receipt_received_at = now
    filing.error = None
    await db.flush()

    for artifact in result.artifacts:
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


@router.post(
    "/companies/{company_id}/aarsregnskap/innsendinger/{aarsregnskap_filing_id}/status",
    openapi_extra=key_send(
        "hente status og kvittering for årsregnskapet fra Altinn",
        id_porten=True,
        id_porten_purpose="aarsregnskap",
    ),
    response_model=AarsregnskapFilingResponse,
)
async def refresh_aarsregnskap_status(
    aarsregnskap_filing_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> AarsregnskapFilingResponse | JSONResponse:
    """Poll Altinn 3 for instance status and archive the receipt PDF if submitted.

    Useful when a board member signed directly in Altinn's web portal or when
    the receipt PDF (``ref-data-as-pdf``) was still being generated right after
    signing. Needs ``ledger:write`` and an active ID-porten login.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(
        context.company, feature="Signering og status for årsregnskap i Altinn"
    )
    filing = await aarsregnskap_service.get_filing(db, context.company, aarsregnskap_filing_id)
    app_url = _require_app_url()
    if not filing.altinn_instance_id:
        raise AarsregnskapNotSubmittableError(
            "Innsendingen har ingen Altinn-instans-ID å hente status for."
        )

    _, id_porten_token = await _call_government_login_for(
        db,
        user,
        missing="Logg inn med ID-porten for å hente status og kvittering fra Altinn.",
        purpose="aarsregnskap",
    )

    try:
        ref = InstanceRef.parse(filing.altinn_instance_id)
        altinn_token = (await _call_exchange_id_porten_token(id_porten_token)).value
        result = await _call_client_for(app_url).fetch_status(ref, token=altinn_token)
    except (AarsregnskapClientError, AltinnInstanceError, AltinnError):
        logger.exception("Årsregnskap status poll failed for filing %s", filing.id)
        from myntos.core.error_messages_en import translate_error_detail
        from myntos.core.i18n import current_language

        return JSONResponse(
            status_code=502,
            content={
                "detail": translate_error_detail(
                    "aarsregnskap_remote",
                    "Klarte ikke å hente status fra Altinn. Prøv igjen senere.",
                    language=current_language(),
                ),
                "code": "aarsregnskap_remote",
                "filing_id": filing.id,
            },
        )

    now = utc_now()
    if result.process_ended:
        has_receipt = any(a.document_type == "kvittering_pdf" for a in result.artifacts)
        if has_receipt:
            filing.status = AarsregnskapFilingStatus.MOTTATT.value
            filing.receipt_received_at = filing.receipt_received_at or now
        elif filing.status != AarsregnskapFilingStatus.MOTTATT.value:
            filing.status = AarsregnskapFilingStatus.SIGNERT.value
        filing.signed_at = filing.signed_at or now
        filing.error = None
        await db.flush()
        for artifact in result.artifacts:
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

    computed = await aarsregnskap_service.build_computed(
        db, context.company, filing.year, today=_call_today_norway()
    )
    filing = await aarsregnskap_service.get_filing(db, context.company, filing.id)
    return _filing_resp(filing, current_hash=computed.content_hash)


@router.get(
    "/companies/{company_id}/aarsregnskap/innsendinger/{aarsregnskap_filing_id}/dokument",
    openapi_extra=KEY_READ,
)
async def download_archived_document(
    aarsregnskap_filing_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    doc_type: str = Query(alias="type"),
) -> Response:
    """Download an archived XML, PDF attachment, or Altinn receipt from an årsregnskap filing.

    ``type`` is one of ``hovedskjema``, ``underskjema``, ``vedlegg_pdf``,
    ``kvittering_pdf``, or ``signatur_json``. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    allowed_types = {
        "hovedskjema",
        "underskjema",
        "vedlegg_pdf",
        "kvittering_pdf",
        "signatur_json",
    }
    if doc_type not in allowed_types:
        raise InvalidAarsregnskapDataError(f"ukjent dokumenttype: {doc_type}")
    doc = await aarsregnskap_service.get_filing_document(
        db, context.company, aarsregnskap_filing_id, doc_type
    )
    content = await storage.load(doc.storage_key)
    return file_response(
        content,
        media_type=doc.content_type,
        filename=doc.filename,
        disposition="attachment",
        fallback="aarsregnskap-dokument",
    )

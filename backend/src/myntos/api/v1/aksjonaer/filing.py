"""RF-1086 Skatteetaten submission and archived filing document routes."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status
from fastapi.responses import JSONResponse

from myntos.aksjonaer import compute, service, xmlwriter
from myntos.aksjonaer.errors import (
    AksjonaerConfirmationRequiredError,
    AksjonaerNotReadyError,
    AksjonaerRemoteError,
    AksjonaerSubmissionNotAvailableError,
    InvalidAksjonaerDataError,
    ShareClassNotFoundError,
)
from myntos.aksjonaer.models import AksjonaerFilingStatus
from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_send,
)
from myntos.api.files import file_response
from myntos.auth.maskinporten.client import MaskinportenError
from myntos.core.config import get_settings
from myntos.core.formatting import filename_orgnr
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.altinn.errors import SystemUserNotApprovedError
from myntos.domain.arsoppgjor.findings import Severity
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import aksjonaer as ske_aksjonaer

from .helpers import (
    _call_get_token_provider,
    _call_today,
    _failed_submission,
    _filing_response,
    _uncertain_submission,
    is_submission_available,
    logger,
)
from .schemas import AksjonaerFilingResponse, SendAksjonaerBody

router = APIRouter(tags=["aksjonaer"])


# --- RF-1086 submission -----------------------------------------------------------


@router.post(
    "/companies/{company_id}/aksjonaer/send",
    response_model=None,
    openapi_extra=key_send("sende inn aksjonærregisteroppgaven til Skatteetaten"),
)
async def send_aksjonaer(
    body: SendAksjonaerBody,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> AksjonaerFilingResponse | JSONResponse:
    """File Aksjonærregisteroppgaven (RF-1086) for one share class and income year.

    Executes Skatteetaten's three-step RF-1086 API protocol with the company's
    approved Altinn 3 systembruker:

    1. ``POST /{aar}/1086H`` with the generated Hovedskjema XML and a fresh
       UUID ``idempotencyKey``.
    2. ``POST /{aar}/{hovedskjemaId}/1086U`` once per shareholder with opening
       holdings, closing holdings, or events in ``aar``.
    3. ``POST /{aar}/{hovedskjemaId}/bekreft?antall_underskjema={n}`` to finalise
       the submission and receive Skatteetaten's ``oppgavegiversLeveranseReferanse``,
       ``dialogId``, and ``forsendelseId``.

    Archives the exact submitted Hovedskjema and Underskjema XMLs in append-only
    document storage. A failure partway through is persisted as status
    ``feilet`` (with ``hovedskjema_id`` if created) and answered with 502.

    **A key's request always waits for its person** (``key_send``): 202
    ``approval_pending``, whatever the key may do on its own.

    Refusals: 422 ``aksjonaer_confirmation_required`` if ``bekreftet`` is false;
    422 ``invalid_aksjonaer_data`` if contact email is missing or multiple share
    classes exist without ``share_class_id``; 404 ``share_class_not_found``;
    409 ``aksjonaer_not_ready`` while blocking ``feil`` findings exist; 409
    ``system_user_not_approved``; 503 ``aksjonaer_submission_not_available``;
    502 ``aksjonaer_remote``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    company = context.company
    require_non_test_company(company, feature="Innsending av aksjonærregisteroppgaven (RF-1086)")
    if not body.bekreftet:
        raise AksjonaerConfirmationRequiredError(
            "Bekreft at opplysningene i aksjonærregisteroppgaven er kontrollert før innsending."
        )

    if not service.is_year_over(company, body.aar, _call_today()):
        raise AksjonaerNotReadyError(
            f"Inntektsåret {body.aar} er ikke avsluttet ennå. "
            f"Aksjonærregisteroppgaven kan sendes fra 1. januar {body.aar + 1} "
            "(eller tidligere dersom selskapet er avviklet i inntektsåret)."
        )

    settings = get_settings()
    if not is_submission_available(settings):
        raise AksjonaerSubmissionNotAvailableError(
            "Innsending av aksjonærregisteroppgaven er ikke satt opp i denne installasjonen."
        )

    sysuser = await systemuser_service.approved_for_resource(
        db, company, systemregister.AKSJONAERREGISTER_RESOURCE
    )
    if sysuser is None:
        raise SystemUserNotApprovedError(
            "Selskapet har ikke en godkjent Altinn-systembruker for aksjonærregisteroppgaven "
            "ennå. Opprett og godkjenn systembrukeren under Innstillinger for selskapet."
        )

    classes = await service.list_share_classes(db, company)
    shareholders = await service.list_shareholders(db, company)

    if body.share_class_id is not None:
        target_sc = next((sc for sc in classes if sc.id == body.share_class_id), None)
        if target_sc is None:
            raise ShareClassNotFoundError("finner ikke aksjeklassen")
    elif len(classes) == 1:
        target_sc = classes[0]
    elif not classes:
        raise AksjonaerNotReadyError("Selskapet har ingen aksjeklasse registrert ennå.")
    else:
        raise InvalidAksjonaerDataError(
            "Selskapet har flere aksjeklasser. Oppgi hvilken aksjeklasse som skal sendes inn."
        )

    contact_email = (body.contact_email or company.email or user.email or "").strip()
    if not contact_email:
        raise InvalidAksjonaerDataError(
            "Oppgi en kontakt-e-post før innsending av aksjonærregisteroppgaven."
        )

    ledger_cap = await service.ledger_share_capital_for_year(db, company, body.aar)
    computed = compute.compute_year(
        company=company,
        year=body.aar,
        share_classes=classes,
        shareholders=shareholders,
        contact_email=contact_email,
        ledger_share_capital=ledger_cap,
    )
    target_computed = next(c for c in computed.classes if c.share_class.id == target_sc.id)
    blocking = [
        f.message
        for f in (*computed.findings, *target_computed.findings)
        if f.severity is Severity.FEIL
    ]
    if blocking:
        raise AksjonaerNotReadyError(" ".join(blocking))

    contact = xmlwriter.ContactInfo(
        email=contact_email,
        name=(body.contact_name or user.full_name or "").strip() or None,
        role=(body.contact_role or "").strip() or None,
        phone=(body.contact_phone or company.phone or "").strip() or None,
    )
    orgnr = require_company_orgnr(
        company, feature="Aksjeeierbok og aksjonærregisteroppgaven (RF-1086)"
    )
    built = xmlwriter.build_filing_xml(target_computed, company, contact)

    await service.lock_share_class(db, company, target_sc.id)
    inflight = await service.latest_inflight_filing(
        db,
        company,
        share_class_id=target_sc.id,
        share_class_code=target_sc.code,
        year=body.aar,
        allow_recover=body.prov_paa_nytt,
    )
    if inflight is not None:
        raise AksjonaerNotReadyError(
            "Det pågår allerede en innsending av aksjonærregisteroppgaven for denne "
            "aksjeklassen og året, eller en tidligere innsending stoppet underveis. "
            "Kontroller status i Altinn før du sender på nytt."
        )
    previous = await service.latest_confirmed_filing(
        db,
        company,
        share_class_id=target_sc.id,
        share_class_code=target_sc.code,
        year=body.aar,
    )
    if previous is not None and previous.content_hash == built.content_hash:
        raise AksjonaerNotReadyError(
            f"Aksjonærregisteroppgaven for aksjeklasse {target_sc.code} og inntektsåret "
            f"{body.aar} er allerede sendt inn med de samme opplysningene. Gjør først "
            "endringer i aksjeeierboken hvis du skal sende en endringsmelding."
        )

    try:
        token = await _call_get_token_provider().get_access_token(
            [ske_aksjonaer.SCOPE],
            systemuser_org=orgnr,
            external_ref=sysuser.external_ref,
        )
    except MaskinportenError as err:
        logger.exception("Maskinporten system-user token failed for company %s", company.id)
        raise AksjonaerRemoteError(
            "Klarte ikke å hente systembrukertoken fra Maskinporten. Kontroller at "
            "systembrukeren fortsatt er aktiv i Altinn."
        ) from err

    hoved_key = str(uuid.uuid4())
    all_findings = [
        {"severity": f.severity.value, "code": f.code, "message": f.message}
        for f in (*computed.findings, *target_computed.findings)
    ]
    filing = await service.create_filing(
        db,
        company=company,
        share_class_id=target_sc.id,
        share_class_code=target_sc.code,
        year=body.aar,
        status=AksjonaerFilingStatus.SENDT.value,
        hovedskjema_xml=built.hovedskjema_xml,
        underskjema_count=len(built.underskjemaer),
        content_hash=built.content_hash,
        idempotency_key=hoved_key,
        contact_email=contact.email,
        contact_name=contact.name,
        findings=all_findings,
        submitted_by_user_id=user.id,
    )
    # Persist the in-flight SENDT row + idempotency key before contacting Skatteetaten.
    filing_id = filing.id
    await db.commit()

    try:
        hoved_id = await ske_aksjonaer.submit_hovedskjema(
            token,
            year=body.aar,
            xml=built.hovedskjema_xml,
            idempotency_key=hoved_key,
            settings=settings,
        )
        filing.hovedskjema_id = hoved_id
        # Commit hovedskjema_id immediately so a crash during 1086U or bekreft never loses it.
        await db.commit()

        for _, _, under_xml in built.underskjemaer:
            await ske_aksjonaer.submit_underskjema(
                token,
                year=body.aar,
                hovedskjema_id=hoved_id,
                xml=under_xml,
                idempotency_key=str(uuid.uuid4()),
                settings=settings,
            )

        receipt = await ske_aksjonaer.confirm_submission(
            token,
            year=body.aar,
            hovedskjema_id=hoved_id,
            antall_underskjema=len(built.underskjemaer),
            settings=settings,
        )
    except ske_aksjonaer.SkatteetatenAksjonaerError as err:
        logger.exception(
            "RF-1086 submission failed for company %s filing %s (code=%s)",
            company.id,
            filing_id,
            err.code or err.status_code,
        )
        # Match a-melding: only definitive non-timeout, non-conflict 4xx
        # responses prove Skatteetaten did not accept the request. Network
        # timeouts (status_code=None), 408/409, and 5xx keep SENDT so a retry
        # never blindly re-submits without verifying status in Altinn.
        is_definitive_4xx = (
            err.status_code is not None
            and 400 <= err.status_code < 500
            and err.status_code not in (408, 409)
        )
        if not is_definitive_4xx:
            uncertain_detail = (
                "Svaret fra Skatteetaten gikk tapt eller ble avbrutt etter at "
                "aksjonærregisteroppgaven ble sendt "
                f"({err.user_message()}). Oppgaven kan likevel være mottatt. "
                "Kontroller status i Altinn før du eventuelt sender på nytt."
            )
            response = _uncertain_submission(filing, uncertain_detail)
        else:
            response = _failed_submission(filing, err.user_message())
        await db.commit()
        return response
    except BaseException as err:
        # Once the SENDT row is committed and we have started contacting
        # Skatteetaten, an unexpected disconnect or cancellation leaves remote
        # state uncertain: keep SENDT and warn the user to check Altinn.
        # Rows without hovedskjema_id still auto-recover after the stale
        # timeout or immediately with prov_paa_nytt=True.
        filing.status = AksjonaerFilingStatus.SENDT.value
        filing.error = (
            "Tilkoblingen mot Skatteetaten ble avbrutt etter innsending. "
            "Oppgaven kan likevel være mottatt. Kontroller status i Altinn før du "
            f"sender på nytt ({str(err) or type(err).__name__})."
        )[:1000]
        await db.commit()
        raise

    # Commit confirmed receipt immediately before archiving XMLs so a storage
    # failure or crash can never roll back the confirmed filing.
    filing.status = AksjonaerFilingStatus.BEKREFTET.value
    filing.leveranse_referanse = receipt.leveranse_referanse
    filing.dialog_id = receipt.dialog_id
    filing.forsendelse_id = receipt.forsendelse_id
    await db.commit()

    # Archive the exact XMLs sent; never undo a confirmed filing if storage fails.
    try:
        await service.store_filing_document(
            db,
            company=company,
            filing=filing,
            storage=storage,
            document_type="hovedskjema",
            filename=f"RF-1086-hovedskjema-{orgnr}-{body.aar}-{target_sc.code}.xml",
            content_type="application/xml",
            content=built.hovedskjema_xml.encode("utf-8"),
        )
        for idx, (holder_id, _, under_xml) in enumerate(built.underskjemaer, start=1):
            await service.store_filing_document(
                db,
                company=company,
                filing=filing,
                storage=storage,
                document_type=f"underskjema_{holder_id}",
                filename=(f"RF-1086-U-{orgnr}-{body.aar}-{target_sc.code}-{idx}.xml"),
                content_type="application/xml",
                content=under_xml.encode("utf-8"),
            )
        await db.commit()
    except Exception:
        await db.rollback()
        await db.refresh(company)
        logger.exception("RF-1086 archive failed for confirmed filing %s", filing_id)

    reloaded = await service.get_filing(db, company, filing_id)
    return _filing_response(reloaded)


# --- Reading archived filings -----------------------------------------------------


@router.get(
    "/companies/{company_id}/aksjonaer/innsendinger/{aksjonaer_filing_id}",
    openapi_extra=KEY_READ,
)
async def get_aksjonaer_filing(
    aksjonaer_filing_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> AksjonaerFilingResponse:
    """Read one RF-1086 filing attempt, its Skatteetaten receipt IDs, and archived documents.

    Refusals: 404 ``aksjonaer_filing_not_found``. Needs ``ledger:read``; a key
    needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    filing = await service.get_filing(db, context.company, aksjonaer_filing_id)
    return _filing_response(filing)


@router.get("/companies/{company_id}/aksjonaer/innsendinger/{aksjonaer_filing_id}/dokument")
async def get_aksjonaer_filing_document(
    aksjonaer_filing_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    document_type: Annotated[str, Query(alias="type", max_length=64)] = "hovedskjema",
) -> Response:
    """Download an archived XML or receipt document from a submitted RF-1086 filing.

    ``type`` is ``hovedskjema`` or any ``document_type`` listed on the filing's
    ``documents`` (such as ``underskjema_{shareholder_id}``).

    Closed to agent keys and read-only viewers because archived RF-1086-U
    underskjema XMLs contain unmasked 11-digit shareholder national IDs
    (fødselsnummer).

    Refusals: 404 ``aksjonaer_filing_not_found`` or
    ``aksjonaer_document_not_found``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    filing = await service.get_filing(db, context.company, aksjonaer_filing_id)
    stored = next((d for d in filing.documents if d.document_type == document_type), None)
    if stored is not None:
        return file_response(
            await storage.load(stored.storage_key),
            media_type=stored.content_type,
            filename=stored.filename,
            disposition="attachment",
            fallback="RF-1086.xml",
        )
    if document_type == "hovedskjema":
        slug = filename_orgnr(context.company.orgnr, company_id=context.company.id)
        filename = (
            f"RF-1086-hovedskjema-{slug}-{filing.year}-{filing.share_class_code}-{filing.id}.xml"
        )
        return file_response(
            filing.hovedskjema_xml.encode("utf-8"),
            media_type="application/xml",
            filename=filename,
            disposition="attachment",
            fallback="RF-1086.xml",
        )
    # Trigger domain 404 when neither archived nor built-in hovedskjema.
    await service.get_filing_document(
        db, company=context.company, filing_id=aksjonaer_filing_id, document_type=document_type
    )
    return Response(status_code=status.HTTP_404_NOT_FOUND)

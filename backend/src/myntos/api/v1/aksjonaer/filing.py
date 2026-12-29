"""RF-1086 Skatteetaten submission and archived filing document routes."""

from __future__ import annotations

import hashlib
import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from myntos.aksjonaer import compute, service, xmlwriter
from myntos.aksjonaer.errors import (
    AksjonaerConfirmationRequiredError,
    AksjonaerFilingNotFoundError,
    AksjonaerNotReadyError,
    AksjonaerRemoteError,
    AksjonaerSubmissionNotAvailableError,
    InvalidAksjonaerDataError,
    ShareClassNotFoundError,
)
from myntos.aksjonaer.models import AksjonaerFiling, AksjonaerFilingStatus
from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_send,
)
from myntos.api.files import file_response
from myntos.api.v1._altinn_inflight import (
    delete_orphan_blobs,
    rollback_and_delete_orphan_blobs,
    run_uninterruptible,
)
from myntos.auth.maskinporten.client import MaskinportenError
from myntos.core.config import get_settings
from myntos.core.formatting import filename_orgnr
from myntos.db.session import release_db_before_io
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.altinn.errors import SystemUserNotApprovedError
from myntos.domain.arsoppgjor.findings import Severity
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import aksjonaer as ske_aksjonaer

from .helpers import (
    _call_get_token_provider,
    _call_today,
    _failed_submission,
    _filing_response,
    _PgIdPath,
    _uncertain_submission,
    is_submission_available,
    lock_company_for_aksjonaer_write,
    logger,
    refresh_company_system_users,
)
from .schemas import AksjonaerFilingResponse, SendAksjonaerBody

router = APIRouter(tags=["aksjonaer"])


async def _lock_company_and_aksjonaer_filing(
    db: DbSession, company_id: int, filing_id: int
) -> AksjonaerFiling:
    """Acquire canonical ``Company -> AksjonaerFiling FOR UPDATE`` with fresh state."""
    await db.execute(select(Company.id).where(Company.id == company_id).with_for_update())
    row: AksjonaerFiling | None = await db.scalar(
        select(AksjonaerFiling)
        .where(
            AksjonaerFiling.id == filing_id,
            AksjonaerFiling.company_id == company_id,
        )
        .options(selectinload(AksjonaerFiling.documents))
        .with_for_update(of=AksjonaerFiling)
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise AksjonaerFilingNotFoundError("finner ikke aksjonærregisteroppgaven")
    return row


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

    async def _guard_inflight_and_duplicate(
        *,
        target_company: Company,
        sc_id: int,
        sc_code: str,
        content_hash: str,
        recover: bool,
    ) -> None:
        inflight = await service.latest_inflight_filing(
            db,
            target_company,
            share_class_id=sc_id,
            share_class_code=sc_code,
            year=body.aar,
            allow_recover=body.prov_paa_nytt,
            recover=recover,
        )
        if inflight is not None:
            raise AksjonaerNotReadyError(
                "Det pågår allerede en innsending av aksjonærregisteroppgaven for denne "
                "aksjeklassen og året, eller en tidligere innsending stoppet underveis. "
                "Kontroller status i Altinn før du sender på nytt."
            )
        previous = await service.latest_confirmed_filing(
            db,
            target_company,
            share_class_id=sc_id,
            share_class_code=sc_code,
            year=body.aar,
        )
        if previous is not None and previous.content_hash == content_hash:
            raise AksjonaerNotReadyError(
                f"Aksjonærregisteroppgaven for aksjeklasse {sc_code} og inntektsåret "
                f"{body.aar} er allerede sendt inn med de samme opplysningene. Gjør først "
                "endringer i aksjeeierboken hvis du skal sende en endringsmelding."
            )

    # Read-only pre-check (recover=False) before releasing DB and fetching Maskinporten token.
    await _guard_inflight_and_duplicate(
        target_company=company,
        sc_id=target_sc.id,
        sc_code=target_sc.code,
        content_hash=built.content_hash,
        recover=False,
    )
    company_id = company.id
    membership_id = context.membership.id
    actor_user_id = context.membership.user_id
    session_id = context.session.id if context.session is not None else None
    agent_key_id = context.agent_key.id if context.agent_key is not None else None
    target_sc_id = target_sc.id
    sysuser_external_ref = sysuser.external_ref
    await release_db_before_io(db)

    try:
        token = await _call_get_token_provider().get_access_token(
            [ske_aksjonaer.SCOPE],
            systemuser_org=orgnr,
            external_ref=sysuser_external_ref,
        )
    except MaskinportenError as err:
        logger.exception("Maskinporten system-user token failed for company %s", company_id)
        raise AksjonaerRemoteError(
            "Klarte ikke å hente systembrukertoken fra Maskinporten. Kontroller at "
            "systembrukeren fortsatt er aktiv i Altinn."
        ) from err

    # Re-lock User -> Company -> ShareClass in canonical order, re-verify active
    # caller/session/agent-key/membership/2FA/open-company/orgnr/systembruker,
    # reload fresh register state (eliminating TOCTOU drift during Maskinporten
    # I/O), re-check in-flight/duplicate guards (with recovery), and commit SENDT
    # BEFORE contacting Skatteetaten.
    fresh_company, _, fresh_user = await lock_company_for_aksjonaer_write(
        db,
        company_id=company_id,
        membership_id=membership_id,
        user_id=actor_user_id,
        session_id=session_id,
        agent_key_id=agent_key_id,
        feature="Innsending av aksjonærregisteroppgaven (RF-1086)",
        expected_orgnr=orgnr,
        orgnr_changed_detail=(
            "organisasjonsnummeret ble endret mens oppslaget mot Skatteetaten pågikk. Prøv igjen."
        ),
    )
    if not service.is_year_over(fresh_company, body.aar, _call_today()):
        raise AksjonaerNotReadyError(
            f"Inntektsåret {body.aar} er ikke avsluttet ennå. "
            f"Aksjonærregisteroppgaven kan sendes fra 1. januar {body.aar + 1} "
            "(eller tidligere dersom selskapet er avviklet i inntektsåret)."
        )
    await refresh_company_system_users(db, fresh_company.id)
    fresh_sysuser = await systemuser_service.approved_for_resource(
        db, fresh_company, systemregister.AKSJONAERREGISTER_RESOURCE
    )
    if fresh_sysuser is None or fresh_sysuser.external_ref != sysuser_external_ref:
        raise SystemUserNotApprovedError(
            "Selskapet har ikke en godkjent Altinn-systembruker for aksjonærregisteroppgaven "
            "ennå. Opprett og godkjenn systembrukeren under Innstillinger for selskapet."
        )

    await service.lock_share_class(db, fresh_company, target_sc_id)
    classes = await service.list_share_classes(db, fresh_company, populate_existing=True)
    shareholders = await service.list_shareholders(db, fresh_company, populate_existing=True)
    locked_sc = next((sc for sc in classes if sc.id == target_sc_id), None)
    if locked_sc is None:
        raise ShareClassNotFoundError("finner ikke aksjeklassen")
    target_sc = locked_sc
    contact_email = (body.contact_email or fresh_company.email or fresh_user.email or "").strip()
    if not contact_email:
        raise InvalidAksjonaerDataError(
            "Oppgi en kontakt-e-post før innsending av aksjonærregisteroppgaven."
        )
    contact = xmlwriter.ContactInfo(
        email=contact_email,
        name=(body.contact_name or fresh_user.full_name or "").strip() or None,
        role=(body.contact_role or "").strip() or None,
        phone=(body.contact_phone or fresh_company.phone or "").strip() or None,
    )
    ledger_cap = await service.ledger_share_capital_for_year(db, fresh_company, body.aar)
    computed = compute.compute_year(
        company=fresh_company,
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
    built = xmlwriter.build_filing_xml(target_computed, fresh_company, contact)
    await _guard_inflight_and_duplicate(
        target_company=fresh_company,
        sc_id=target_sc.id,
        sc_code=target_sc.code,
        content_hash=built.content_hash,
        recover=True,
    )

    hoved_key = str(uuid.uuid4())
    all_findings = [
        {"severity": f.severity.value, "code": f.code, "message": f.message}
        for f in (*computed.findings, *target_computed.findings)
    ]
    filing = await service.create_filing(
        db,
        company=fresh_company,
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
        submitted_by_user_id=fresh_user.id,
    )
    # Persist the in-flight SENDT row + idempotency key before contacting Skatteetaten.
    filing_id = filing.id
    await db.commit()

    async def _persist_hovedskjema_id(new_hoved_id: str) -> None:
        locked = await _lock_company_and_aksjonaer_filing(db, company_id, filing_id)
        locked.hovedskjema_id = new_hoved_id
        await db.commit()

    async def _record_remote_error(
        err: ske_aksjonaer.SkatteetatenAksjonaerError,
    ) -> AksjonaerFilingResponse | JSONResponse:
        await db.rollback()
        await db.refresh(fresh_company)
        locked = await _lock_company_and_aksjonaer_filing(db, company_id, filing_id)
        if locked.status == AksjonaerFilingStatus.BEKREFTET.value:
            resp = _filing_response(locked)
            await db.rollback()
            return resp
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
            response = _uncertain_submission(locked, uncertain_detail)
        else:
            response = _failed_submission(locked, err.user_message())
        await db.commit()
        return response

    async def _record_aborted(
        err: BaseException,
        *,
        known_hoved_id: str | None = None,
    ) -> None:
        await db.rollback()
        await db.refresh(fresh_company)
        locked = await _lock_company_and_aksjonaer_filing(db, company_id, filing_id)
        if locked.status == AksjonaerFilingStatus.BEKREFTET.value:
            await db.rollback()
            return
        if known_hoved_id and not locked.hovedskjema_id:
            locked.hovedskjema_id = known_hoved_id
        locked.status = AksjonaerFilingStatus.SENDT.value
        locked.error = (
            "Tilkoblingen mot Skatteetaten ble avbrutt etter innsending. "
            "Oppgaven kan likevel være mottatt. Kontroller status i Altinn før du "
            f"sender på nytt ({type(err).__name__})."
        )[:1000]
        await db.commit()

    async def _commit_confirmed(receipt_obj: ske_aksjonaer.Leveransebekreftelse) -> None:
        locked = await _lock_company_and_aksjonaer_filing(db, company_id, filing_id)
        locked.status = AksjonaerFilingStatus.BEKREFTET.value
        locked.leveranse_referanse = receipt_obj.leveranse_referanse
        locked.dialog_id = receipt_obj.dialog_id
        locked.forsendelse_id = receipt_obj.forsendelse_id
        locked.error = None
        await db.commit()

    try:
        hoved_id = await ske_aksjonaer.submit_hovedskjema(
            token,
            year=body.aar,
            xml=built.hovedskjema_xml,
            idempotency_key=hoved_key,
            settings=settings,
        )
    except ske_aksjonaer.SkatteetatenAksjonaerError as err:
        logger.exception(
            "RF-1086 hovedskjema failed for company %s filing %s (code=%s)",
            company_id,
            filing_id,
            err.code or err.status_code,
        )
        return await run_uninterruptible(_record_remote_error(err))
    except BaseException as err:
        await run_uninterruptible(_record_aborted(err))
        raise

    # Commit hovedskjema_id immediately so a crash/cancellation during 1086U or bekreft keeps it.
    try:
        await run_uninterruptible(_persist_hovedskjema_id(hoved_id))
    except BaseException as err:
        await run_uninterruptible(_record_aborted(err, known_hoved_id=hoved_id))
        raise

    try:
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
            company_id,
            filing_id,
            err.code or err.status_code,
        )
        return await run_uninterruptible(_record_remote_error(err))
    except BaseException as err:
        await run_uninterruptible(_record_aborted(err))
        raise

    # Commit confirmed receipt immediately before archiving XMLs so a storage
    # failure or cancellation can never roll back the confirmed filing.
    await run_uninterruptible(_commit_confirmed(receipt))

    # Archive the exact XMLs sent: pre-upload all blobs outside any DB
    # transaction, then persist rows in one commit; never undo a confirmed
    # filing if storage or archiving fails.
    archive_items: list[tuple[str, str, bytes]] = [
        (
            "hovedskjema",
            f"RF-1086-hovedskjema-{orgnr}-{body.aar}-{target_sc.code}.xml",
            built.hovedskjema_xml.encode("utf-8"),
        ),
        *[
            (
                f"underskjema_{holder_id}",
                f"RF-1086-U-{orgnr}-{body.aar}-{target_sc.code}-{idx}.xml",
                under_xml.encode("utf-8"),
            )
            for idx, (holder_id, _, under_xml) in enumerate(built.underskjemaer, start=1)
        ],
    ]
    await release_db_before_io(db)
    uploaded_docs: list[tuple[str, str, bytes, str, str]] = []
    upload_failed = False
    try:
        for doc_type, filename, payload_bytes in archive_items:
            digest = hashlib.sha256(payload_bytes).hexdigest()
            key = await storage.save(
                content=payload_bytes,
                filename=filename,
                content_type="application/xml",
            )
            uploaded_docs.append((doc_type, filename, payload_bytes, key, digest))
    except BaseException as err:
        await delete_orphan_blobs(
            storage,
            [key for _, _, _, key, _ in uploaded_docs],
            context=f"RF-1086 archive upload abort (filing {filing_id})",
        )
        if isinstance(err, Exception):
            upload_failed = True
            logger.exception("RF-1086 archive upload failed for confirmed filing %s", filing_id)
        else:
            raise

    if not upload_failed:
        committed = False

        async def _commit_archive() -> None:
            nonlocal committed
            filing = await service.get_filing(db, fresh_company, filing_id)
            for doc_type, filename, payload_bytes, key, digest in uploaded_docs:
                await service.store_filing_document(
                    db,
                    company=fresh_company,
                    filing=filing,
                    document_type=doc_type,
                    filename=filename,
                    content_type="application/xml",
                    content=payload_bytes,
                    storage_key=key,
                    byte_size=len(payload_bytes),
                    sha256=digest,
                )
            await db.commit()
            committed = True

        try:
            await run_uninterruptible(_commit_archive())
        except BaseException as err:
            if not committed:
                await rollback_and_delete_orphan_blobs(
                    db,
                    storage,
                    [key for _, _, _, key, _ in uploaded_docs],
                    context=f"RF-1086 archive db abort (filing {filing_id})",
                )
            if isinstance(err, Exception):
                logger.exception("RF-1086 archive failed for confirmed filing %s", filing_id)
                if not committed:
                    await db.refresh(fresh_company)
            else:
                raise

    reloaded = await service.get_filing(db, fresh_company, filing_id)
    return _filing_response(reloaded)


# --- Reading archived filings -----------------------------------------------------


@router.get(
    "/companies/{company_id}/aksjonaer/innsendinger/{aksjonaer_filing_id}",
    openapi_extra=KEY_READ,
)
async def get_aksjonaer_filing(
    aksjonaer_filing_id: _PgIdPath,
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
    aksjonaer_filing_id: _PgIdPath,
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
    if "\x00" in document_type:
        raise InvalidAksjonaerDataError("feltet inneholder ugyldige tegn")
    filing = await service.get_filing(db, context.company, aksjonaer_filing_id)
    stored = next((d for d in filing.documents if d.document_type == document_type), None)
    if stored is not None:
        await release_db_before_io(db)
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

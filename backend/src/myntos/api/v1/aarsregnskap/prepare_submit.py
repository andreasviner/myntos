"""Årsregnskap Altinn 3 prepare (systembruker) and direct ID-porten send routes."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import or_, select

from myntos.aarsregnskap import pdf as aarsregnskap_pdf
from myntos.aarsregnskap import service as aarsregnskap_service
from myntos.aarsregnskap import xmlwriter
from myntos.aarsregnskap.compute import ComputedAarsregnskap
from myntos.aarsregnskap.errors import (
    AarsregnskapNotSubmittableError,
    AarsregnskapSubmissionNotAvailableError,
)
from myntos.aarsregnskap.models import AarsregnskapFiling, AarsregnskapFilingStatus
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
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.integrations.aarsregnskap import (
    ACTION_CONFIRM,
    DATA_TYPE_HOVEDSKJEMA,
    DATA_TYPE_UNDERSKJEMA,
    DATA_TYPE_VEDLEGG,
    XML_CONTENT_TYPE,
    AarsregnskapClient,
    AarsregnskapClientError,
    has_blocking_validation_errors,
    portal_url_for,
)
from myntos.integrations.altinn import systemregister
from myntos.integrations.altinn.attachments import AARSREGNSKAP_ATTACHMENT_RULES
from myntos.integrations.altinn.instances import AltinnInstanceError, InstanceRef
from myntos.integrations.altinn.tokens import AltinnError

from .helpers import (
    _UNCERTAIN_SIGN_DETAIL,
    _call_client_for,
    _call_exchange_id_porten_token,
    _call_government_login_for,
    _call_machine_tokens,
    _call_today_norway,
    _filing_resp,
    _finding_dict,
    _is_uncertain_signing_error,
    _require_app_url,
    _require_ready_and_confirmed,
    logger,
)
from .schemas import AarsregnskapFilingResponse, PreparePayload, SendWithIdPortenPayload

router = APIRouter(tags=["aarsregnskap"])


@dataclass(frozen=True)
class _DurablePrepareResult:
    """Committed filing metadata produced by :func:`_prepare_instance_durably`."""

    filing_id: int
    ref: InstanceRef
    hovedskjema_data_id: str | None
    underskjema_data_id: str | None
    locked: bool
    validation_issues: list[dict[str, Any]]


def _remote_error_response(
    detail_nb: str, *, filing_id: int, altinn_instance_id: str | None
) -> JSONResponse:
    from myntos.core.error_messages_en import translate_error_detail
    from myntos.core.i18n import current_language

    return JSONResponse(
        status_code=502,
        content={
            "detail": translate_error_detail(
                "aarsregnskap_remote",
                detail_nb,
                language=current_language(),
            ),
            "code": "aarsregnskap_remote",
            "filing_id": filing_id,
            "altinn_instance_id": altinn_instance_id,
        },
    )


async def _lock_and_guard_active_filing(
    db: DbSession,
    *,
    company: Company,
    year: int,
    content_hash: str,
) -> None:
    """Serialize concurrent prepares per company and stop duplicate Altinn instances."""
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    existing_active = await db.scalar(
        select(AarsregnskapFiling)
        .where(
            AarsregnskapFiling.company_id == company.id,
            AarsregnskapFiling.year == year,
            AarsregnskapFiling.status.in_(
                (
                    AarsregnskapFilingStatus.KLARGJORT.value,
                    AarsregnskapFilingStatus.LAAST.value,
                )
            ),
            AarsregnskapFiling.error.is_(None),
            or_(
                AarsregnskapFiling.altinn_instance_id.is_(None),
                AarsregnskapFiling.content_hash == content_hash,
            ),
        )
        .limit(1)
    )
    if existing_active is not None:
        raise AarsregnskapNotSubmittableError(
            f"Det finnes allerede en aktiv innsending av årsregnskapet for {year} "
            "med de samme tallene. Signer den eksisterende innsendingen eller oppdater "
            "status fra Altinn."
        )


async def _prepare_instance_durably(
    db: DbSession,
    *,
    company: Company,
    year: int,
    orgnr: str,
    auth_method: str,
    computed: ComputedAarsregnskap,
    hoved_xml: str,
    underskjema_xml: str,
    attachments: list[tuple[str, bytes, str]] | None,
    findings_json: list[dict[str, Any]],
    user_id: int | None,
    client: AarsregnskapClient,
    altinn_token: str,
    lock: bool,
    error_detail_nb: str,
) -> _DurablePrepareResult | JSONResponse:
    """Create the Altinn instance, commit its ID immediately, then upload/validate/lock.

    Persisting the ``AarsregnskapFiling`` row and committing ``altinn_instance_id``
    strictly before uploading XMLs or locking guarantees that a crash or timeout
    mid-flight never loses track of the live Altinn instance.
    """
    filing = await aarsregnskap_service.create_filing(
        db,
        company=company,
        year=year,
        status=AarsregnskapFilingStatus.KLARGJORT.value,
        auth_method=auth_method,
        altinn_instance_id=None,
        hovedskjema_data_id=None,
        underskjema_data_id=None,
        altinn_portal_url=None,
        content_hash=computed.content_hash,
        aarsresultat=Decimal(computed.aarsresultat),
        sum_eiendeler=Decimal(computed.sum_eiendeler),
        sum_egenkapital=Decimal(computed.sum_egenkapital),
        fastsettelsedato=computed.draft.approval_date,
        bekreftende_representant=computed.draft.confirming_representative,
        hovedskjema_xml=hoved_xml,
        underskjema_xml=underskjema_xml,
        validation_issues=[],
        findings=findings_json,
        created_by_user_id=user_id,
    )
    filing_id = filing.id
    company_id = company.id
    ref: InstanceRef | None = None
    hoved_id: str | None = None
    under_id: str | None = None
    portal_url: str | None = None
    issues: list[dict[str, Any]] = []

    try:
        instance = await client._apps.create_instance(
            token=altinn_token,
            organisation_number=orgnr,
        )
        ref = instance.ref
        portal_url = portal_url_for(client.app_url, ref)
        hoved_el = instance.element_of_type(DATA_TYPE_HOVEDSKJEMA)
        under_el = instance.element_of_type(DATA_TYPE_UNDERSKJEMA)
        hoved_id = hoved_el.id if hoved_el is not None else None
        under_id = under_el.id if under_el is not None else None

        # Commit the live Altinn instance ID immediately before any upload or
        # validation step so a mid-flight crash can never lose the instance ID.
        filing.altinn_instance_id = ref.path
        filing.altinn_portal_url = portal_url
        filing.hovedskjema_data_id = hoved_id
        filing.underskjema_data_id = under_id
        await db.commit()

        hoved_bytes = hoved_xml.encode("utf-8")
        under_bytes = underskjema_xml.encode("utf-8")
        if hoved_el is not None:
            await client._apps.replace_data(
                ref,
                token=altinn_token,
                element_id=hoved_el.id,
                content=hoved_bytes,
                content_type=XML_CONTENT_TYPE,
                filename="hovedskjema.xml",
            )
        else:
            uploaded_hoved = await client._apps.upload_data(
                ref,
                token=altinn_token,
                data_type=DATA_TYPE_HOVEDSKJEMA,
                content=hoved_bytes,
                content_type=XML_CONTENT_TYPE,
                filename="hovedskjema.xml",
            )
            hoved_id = uploaded_hoved.id

        if under_el is not None:
            await client._apps.replace_data(
                ref,
                token=altinn_token,
                element_id=under_el.id,
                content=under_bytes,
                content_type=XML_CONTENT_TYPE,
                filename="selskapsregnskap.xml",
            )
        else:
            uploaded_under = await client._apps.upload_data(
                ref,
                token=altinn_token,
                data_type=DATA_TYPE_UNDERSKJEMA,
                content=under_bytes,
                content_type=XML_CONTENT_TYPE,
                filename="selskapsregnskap.xml",
            )
            under_id = uploaded_under.id

        if attachments:
            await client._apps.upload_attachments(
                ref,
                token=altinn_token,
                data_type=DATA_TYPE_VEDLEGG,
                files=attachments,
                rules=AARSREGNSKAP_ATTACHMENT_RULES,
                deduplicate=True,
            )

        issues = await client._apps.validate_instance(ref, token=altinn_token)
        locked = False
        if lock and not has_blocking_validation_errors(issues):
            await client._apps.process_next(ref, token=altinn_token, action=ACTION_CONFIRM)
            locked = True
    except (AarsregnskapClientError, AltinnInstanceError, AltinnError) as err:
        logger.exception(
            "Årsregnskap %s prepare failed for company %s filing %s",
            auth_method,
            company_id,
            filing_id,
        )
        persisted = await db.scalar(
            select(AarsregnskapFiling).where(
                AarsregnskapFiling.id == filing_id,
                AarsregnskapFiling.company_id == company_id,
            )
        )
        if persisted is not None:
            persisted.status = AarsregnskapFilingStatus.FEILET.value
            if ref is not None:
                persisted.altinn_instance_id = ref.path
            if portal_url is not None:
                persisted.altinn_portal_url = portal_url
            if hoved_id is not None:
                persisted.hovedskjema_data_id = hoved_id
            if under_id is not None:
                persisted.underskjema_data_id = under_id
            persisted.validation_issues = issues
            persisted.error = str(err)[:1000]
            await db.commit()
        return _remote_error_response(
            error_detail_nb,
            filing_id=filing_id,
            altinn_instance_id=ref.path if ref is not None else None,
        )
    except BaseException as err:
        persisted = await db.scalar(
            select(AarsregnskapFiling).where(
                AarsregnskapFiling.id == filing_id,
                AarsregnskapFiling.company_id == company_id,
            )
        )
        if persisted is not None:
            persisted.status = AarsregnskapFilingStatus.FEILET.value
            persisted.error = (str(err) or type(err).__name__)[:1000]
            await db.commit()
        raise

    persisted_ok = await db.scalar(
        select(AarsregnskapFiling).where(
            AarsregnskapFiling.id == filing_id,
            AarsregnskapFiling.company_id == company_id,
        )
    )
    assert persisted_ok is not None  # noqa: S101
    now = utc_now()
    persisted_ok.hovedskjema_data_id = hoved_id
    persisted_ok.underskjema_data_id = under_id
    persisted_ok.validation_issues = issues
    persisted_ok.status = (
        AarsregnskapFilingStatus.LAAST.value if locked else AarsregnskapFilingStatus.KLARGJORT.value
    )
    persisted_ok.locked_at = now if locked else None
    await db.commit()

    return _DurablePrepareResult(
        filing_id=filing_id,
        ref=ref,
        hovedskjema_data_id=hoved_id,
        underskjema_data_id=under_id,
        locked=locked,
        validation_issues=issues,
    )


async def _archive_prepared_documents(
    db: DbSession,
    storage: Storage,
    *,
    company: Company,
    filing: AarsregnskapFiling,
    year: int,
    hoved_xml: str,
    under_xml: str,
    hovedskjema_data_id: str | None,
    underskjema_data_id: str | None,
    pdf_bytes: bytes | None,
) -> None:
    await aarsregnskap_service.archive_document(
        db,
        storage,
        company=company,
        filing=filing,
        document_type="hovedskjema",
        filename=f"aarsregnskap-{year}-hovedskjema.xml",
        content_type="application/xml",
        content=hoved_xml.encode("utf-8"),
        external_document_id=hovedskjema_data_id,
    )
    await aarsregnskap_service.archive_document(
        db,
        storage,
        company=company,
        filing=filing,
        document_type="underskjema",
        filename=f"aarsregnskap-{year}-selskapsregnskap.xml",
        content_type="application/xml",
        content=under_xml.encode("utf-8"),
        external_document_id=underskjema_data_id,
    )
    if pdf_bytes is not None:
        await aarsregnskap_service.archive_document(
            db,
            storage,
            company=company,
            filing=filing,
            document_type="vedlegg_pdf",
            filename=f"aarsregnskap-{year}.pdf",
            content_type="application/pdf",
            content=pdf_bytes,
        )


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

    company = context.company
    computed = await aarsregnskap_service.build_computed(
        db, company, payload.aar, today=_call_today_norway()
    )
    _require_ready_and_confirmed(
        computed,
        bekreftet=payload.bekreftet,
        aarsresultat=payload.aarsresultat,
        sum_eiendeler=payload.sum_eiendeler,
    )

    sys_user = await systemuser_service.approved_for_resource(
        db, company, systemregister.AARSREGNSKAP_RESOURCE
    )
    if sys_user is None:
        raise SystemUserNotApprovedError(
            "Selskapet har ingen godkjent Altinn-systembruker med tilgang til årsregnskap "
            "(app_brg_aarsregnskap-vanlig-202406). Godkjenn systembruker under Innstillinger "
            "eller bruk ID-porten-innsending i stedet."
        )

    hoved_xml = xmlwriter.render_hovedskjema(company, computed)
    under_xml = xmlwriter.render_underskjema(computed)
    pdf_bytes = (
        aarsregnskap_pdf.render_aarsregnskap_pdf(company, computed)
        if payload.legg_ved_pdf
        else None
    )
    attachments = (
        [(f"aarsregnskap-{payload.aar}.pdf", pdf_bytes, "application/pdf")]
        if pdf_bytes is not None
        else None
    )
    findings_json = [_finding_dict(f) for f in computed.findings]
    error_detail_nb = (
        "Klarte ikke å klargjøre årsregnskapet i Altinn. Kontroller feilen og prøv igjen."
    )

    await _lock_and_guard_active_filing(
        db, company=company, year=payload.aar, content_hash=computed.content_hash
    )

    try:
        altinn_token = await _call_machine_tokens().get_token(
            systemuser_org=orgnr,
            external_ref=sys_user.external_ref,
        )
    except (AltinnError, MaskinportenError) as err:
        logger.exception("Årsregnskap systembruker token failed for company %s", company.id)
        failed = await aarsregnskap_service.create_filing(
            db,
            company=company,
            year=payload.aar,
            status=AarsregnskapFilingStatus.FEILET.value,
            auth_method="systembruker",
            altinn_instance_id=None,
            hovedskjema_data_id=None,
            underskjema_data_id=None,
            altinn_portal_url=None,
            content_hash=computed.content_hash,
            aarsresultat=Decimal(computed.aarsresultat),
            sum_eiendeler=Decimal(computed.sum_eiendeler),
            sum_egenkapital=Decimal(computed.sum_egenkapital),
            fastsettelsedato=computed.draft.approval_date,
            bekreftende_representant=computed.draft.confirming_representative,
            hovedskjema_xml=hoved_xml,
            underskjema_xml=under_xml,
            validation_issues=[],
            findings=findings_json,
            created_by_user_id=user.id,
            error=str(err),
        )
        await db.commit()
        return _remote_error_response(error_detail_nb, filing_id=failed.id, altinn_instance_id=None)

    prepared = await _prepare_instance_durably(
        db,
        company=company,
        year=payload.aar,
        orgnr=orgnr,
        auth_method="systembruker",
        computed=computed,
        hoved_xml=hoved_xml,
        underskjema_xml=under_xml,
        attachments=attachments,
        findings_json=findings_json,
        user_id=user.id,
        client=_call_client_for(app_url),
        altinn_token=altinn_token,
        lock=payload.laas,
        error_detail_nb=error_detail_nb,
    )
    if isinstance(prepared, JSONResponse):
        return prepared

    filing_id = prepared.filing_id
    filing = await aarsregnskap_service.get_filing(db, company, filing_id)
    try:
        await _archive_prepared_documents(
            db,
            storage,
            company=company,
            filing=filing,
            year=payload.aar,
            hoved_xml=hoved_xml,
            under_xml=under_xml,
            hovedskjema_data_id=prepared.hovedskjema_data_id,
            underskjema_data_id=prepared.underskjema_data_id,
            pdf_bytes=pdf_bytes,
        )
        await db.commit()
    except Exception:
        await db.rollback()
        await db.refresh(company)
        logger.exception("Årsregnskap archive failed for prepared filing %s", filing_id)
    filing = await aarsregnskap_service.get_filing(db, company, filing_id)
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
    company = context.company
    computed = await aarsregnskap_service.build_computed(
        db, company, payload.aar, today=_call_today_norway()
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

    hoved_xml = xmlwriter.render_hovedskjema(company, computed)
    under_xml = xmlwriter.render_underskjema(computed)
    pdf_bytes = (
        aarsregnskap_pdf.render_aarsregnskap_pdf(company, computed)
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
    error_detail_nb = (
        "Klarte ikke å sende årsregnskapet til Altinn. Kontroller feilen og prøv igjen."
    )

    await _lock_and_guard_active_filing(
        db, company=company, year=payload.aar, content_hash=computed.content_hash
    )

    try:
        altinn_token = (await _call_exchange_id_porten_token(id_porten_token)).value
    except AltinnError as err:
        logger.exception("Årsregnskap ID-porten token exchange failed for company %s", company.id)
        failed = await aarsregnskap_service.create_filing(
            db,
            company=company,
            year=payload.aar,
            status=AarsregnskapFilingStatus.FEILET.value,
            auth_method="id_porten",
            altinn_instance_id=None,
            hovedskjema_data_id=None,
            underskjema_data_id=None,
            altinn_portal_url=None,
            content_hash=computed.content_hash,
            aarsresultat=Decimal(computed.aarsresultat),
            sum_eiendeler=Decimal(computed.sum_eiendeler),
            sum_egenkapital=Decimal(computed.sum_egenkapital),
            fastsettelsedato=computed.draft.approval_date,
            bekreftende_representant=computed.draft.confirming_representative,
            hovedskjema_xml=hoved_xml,
            underskjema_xml=under_xml,
            validation_issues=[],
            findings=findings_json,
            created_by_user_id=user.id,
            error=str(err),
        )
        await db.commit()
        return _remote_error_response(error_detail_nb, filing_id=failed.id, altinn_instance_id=None)

    prepared = await _prepare_instance_durably(
        db,
        company=company,
        year=payload.aar,
        orgnr=orgnr,
        auth_method="id_porten",
        computed=computed,
        hoved_xml=hoved_xml,
        underskjema_xml=under_xml,
        attachments=attachments,
        findings_json=findings_json,
        user_id=user.id,
        client=client,
        altinn_token=altinn_token,
        lock=payload.laas or payload.signer_direkte,
        error_detail_nb=error_detail_nb,
    )
    if isinstance(prepared, JSONResponse):
        return prepared

    filing_id = prepared.filing_id
    altinn_instance_id = prepared.ref.path
    filing = await aarsregnskap_service.get_filing(db, company, filing_id)

    signed_result = None
    if (
        payload.signer_direkte
        and prepared.locked
        and not has_blocking_validation_errors(prepared.validation_issues)
    ):
        try:
            signed_result = await client.sign_and_submit(
                prepared.ref, id_porten_altinn_token=altinn_token
            )
        except (AarsregnskapClientError, AltinnError) as err:
            logger.exception("Årsregnskap ID-porten sign failed for filing %s", filing_id)
            uncertain = _is_uncertain_signing_error(err)
            if uncertain:
                # Keep status LAAST so the user refreshes Altinn status before
                # attempting to sign again rather than seeing a failed row.
                filing.status = AarsregnskapFilingStatus.LAAST.value
                filing.error = f"{_UNCERTAIN_SIGN_DETAIL} ({err})"[:1000]
                detail_nb = _UNCERTAIN_SIGN_DETAIL
            else:
                filing.status = AarsregnskapFilingStatus.FEILET.value
                filing.error = str(err)[:1000]
                detail_nb = error_detail_nb
            await db.commit()
            return _remote_error_response(
                detail_nb, filing_id=filing_id, altinn_instance_id=altinn_instance_id
            )
        except BaseException as err:
            # Lost connection / cancellation / unexpected crash during signing
            # leaves Altinn's state uncertain: keep LAAST and warn the user to
            # refresh status or check Altinn before signing again.
            filing.status = AarsregnskapFilingStatus.LAAST.value
            filing.error = (f"{_UNCERTAIN_SIGN_DETAIL} ({str(err) or type(err).__name__})")[:1000]
            await db.commit()
            raise

        # Commit SIGNERT immediately after Altinn accepts the signature, before
        # archiving documents, so a storage crash can never roll back signing.
        signed_now = utc_now()
        filing.status = AarsregnskapFilingStatus.SIGNERT.value
        filing.signed_by_user_id = user.id
        filing.signed_by_name = user.full_name
        filing.signed_at = signed_now
        filing.error = None
        await db.commit()
        filing = await aarsregnskap_service.get_filing(db, company, filing_id)

    try:
        await _archive_prepared_documents(
            db,
            storage,
            company=company,
            filing=filing,
            year=payload.aar,
            hoved_xml=hoved_xml,
            under_xml=under_xml,
            hovedskjema_data_id=prepared.hovedskjema_data_id,
            underskjema_data_id=prepared.underskjema_data_id,
            pdf_bytes=pdf_bytes,
        )
        if signed_result is not None:
            has_receipt = False
            for artifact in signed_result.artifacts:
                await aarsregnskap_service.archive_document(
                    db,
                    storage,
                    company=company,
                    filing=filing,
                    document_type=artifact.document_type,
                    filename=artifact.filename,
                    content_type=artifact.content_type,
                    content=artifact.content,
                    external_document_id=artifact.external_document_id,
                )
                if artifact.document_type == "kvittering_pdf":
                    has_receipt = True
            if has_receipt:
                filing.status = AarsregnskapFilingStatus.MOTTATT.value
                filing.receipt_received_at = utc_now()
        await db.commit()
    except Exception:
        await db.rollback()
        await db.refresh(company)
        logger.exception("Årsregnskap archive failed for filing %s", filing_id)

    filing = await aarsregnskap_service.get_filing(db, company, filing_id)
    return _filing_resp(filing, current_hash=computed.content_hash)

"""RF-1086 XML/PDF previews, Skatteetaten & Brreg prefill, and XML/ZIP import routes."""

from __future__ import annotations

import contextlib
from dataclasses import asdict
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Query, Response, UploadFile

from myntos.aksjonaer import compute, register_prefill, service, xmlwriter
from myntos.aksjonaer import pdf as aksjonaer_pdf
from myntos.aksjonaer._bounds import MAX_DB_INT32
from myntos.aksjonaer.errors import (
    AksjonaerPrefillNotFoundError,
    AksjonaerRemoteError,
    AksjonaerSubmissionNotAvailableError,
    DuplicateShareClassError,
    InvalidAksjonaerDataError,
    ShareClassNotFoundError,
    ShareholderNotFoundError,
)
from myntos.aksjonaer.models import ShareClass
from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_send,
    key_write,
)
from myntos.api.files import file_response, read_upload_capped
from myntos.api.v1.companies_register import role_to_response as _role_to_response
from myntos.api.v1.enhetsregisteret import RegisteredUnitResponse
from myntos.auth.maskinporten.client import MaskinportenError
from myntos.core.clock import as_utc
from myntos.core.config import get_settings
from myntos.core.formatting import filename_orgnr
from myntos.db.session import release_db_before_io
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.altinn.errors import SystemUserNotApprovedError
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.integrations import brreg
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import aksjonaer as ske_aksjonaer

from .helpers import (
    _call_get_token_provider,
    _call_today,
    _default_year,
    _register_prefill_response,
    _share_class_response,
    _YearQuery,
    is_submission_available,
    lock_company_for_aksjonaer_write,
    logger,
    refresh_company_system_users,
)
from .schemas import (
    PrefillBody,
    PrefillResultResponse,
    RegisterPrefillBody,
    RegisterPrefillImportResponse,
)

router = APIRouter(tags=["aksjonaer"])


# --- XML preview / download -------------------------------------------------------


@router.get("/companies/{company_id}/aksjonaer/xml")
async def preview_aksjonaer_xml(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    aar: Annotated[int, Query(ge=2000, le=2100)],
    klasse: Annotated[str, Query(min_length=2, max_length=2)] = "01",
    skjema: Literal["hovedskjema", "underskjema"] = "hovedskjema",
    aksjonaer_id: Annotated[int | None, Query(ge=1, le=MAX_DB_INT32)] = None,
) -> Response:
    """Download the generated RF-1086 Hovedskjema or RF-1086-U Underskjema XML.

    Builds the exact Skatteetaten XSD-compliant XML from the company's current
    aksjeeierbok for income year ``aar`` and share class code ``klasse``. Pass
    ``skjema=underskjema&aksjonaer_id={id}`` to inspect a single shareholder's
    Underskjema. Read-only; files nothing.

    Closed to agent keys and read-only viewers because RF-1086-U underskjema XML
    contains unmasked 11-digit shareholder national IDs (fødselsnummer).

    Refusals: 404 ``share_class_not_found`` or ``shareholder_not_found``; 422
    ``invalid_aksjonaer_data``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    company = context.company
    orgnr = require_company_orgnr(
        company, feature="Aksjeeierbok og aksjonærregisteroppgaven (RF-1086)"
    )
    classes = await service.list_share_classes(db, company)
    shareholders = await service.list_shareholders(db, company)
    computed = compute.compute_year(
        company=company,
        year=aar,
        share_classes=classes,
        shareholders=shareholders,
        contact_email=company.email or user.email,
    )
    target = next((c for c in computed.classes if c.share_class.code == klasse), None)
    if target is None:
        raise ShareClassNotFoundError(f"finner ikke aksjeklasse {klasse}")

    if skjema == "hovedskjema":
        contact = xmlwriter.ContactInfo(
            email=(company.email or user.email or "").strip() or None,
            name=user.full_name,
            phone=company.phone,
        )
        xml_text = xmlwriter.build_hovedskjema(target, company, contact)
        filename = f"RF-1086-hovedskjema-{orgnr}-{aar}-{klasse}.xml"
    else:
        if aksjonaer_id is None:
            raise InvalidAksjonaerDataError("oppgi aksjonaer_id for å laste ned underskjema")
        holder_state = next(
            (hs for hs in target.shareholders if hs.shareholder.id == aksjonaer_id), None
        )
        if holder_state is None:
            raise ShareholderNotFoundError(
                "finner ikke aksjonæren med beholdning eller hendelser i denne aksjeklassen"
            )
        xml_text = xmlwriter.build_underskjema(target, holder_state, company)
        filename = f"RF-1086-U-{orgnr}-{aar}-{klasse}-{aksjonaer_id}.xml"

    return file_response(
        xml_text.encode("utf-8"),
        media_type="application/xml",
        filename=filename,
        disposition="attachment",
        fallback="RF-1086.xml",
    )


@router.get("/companies/{company_id}/aksjonaer/aksjeeierbok.pdf", openapi_extra=KEY_READ)
async def download_aksjeeierbok_pdf(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    aar: _YearQuery = None,
) -> Response:
    """Download a printable A4 Aksjeeierbok PDF (aksjeloven § 4-5) with masked national IDs."""
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company = context.company
    today = _call_today()
    year = aar if aar is not None else _default_year(today)
    classes = await service.list_share_classes(db, company)
    shareholders = await service.list_shareholders(db, company)
    ledger_cap = await service.ledger_share_capital_for_year(db, company, year)
    computed = compute.compute_year(
        company=company,
        year=year,
        share_classes=classes,
        shareholders=shareholders,
        contact_email=company.email or user.email,
        ledger_share_capital=ledger_cap,
    )
    pdf_bytes = aksjonaer_pdf.render_aksjeeierbok_pdf(company, computed, generated_on=today)
    filename = f"Aksjeeierbok-{filename_orgnr(company.orgnr, company_id=company.id)}-{year}.pdf"
    return file_response(
        pdf_bytes,
        media_type="application/pdf",
        filename=filename,
        disposition="inline",
        fallback="Aksjeeierbok.pdf",
    )


# --- Prefill from Skatteetaten & Brreg / XML import ------------------------------


@router.post(
    "/companies/{company_id}/aksjonaer/prefill",
    openapi_extra=key_send("hente fjorårets aksjonærregisteroppgave fra Skatteetaten"),
)
async def fetch_aksjonaer_prefill(
    body: PrefillBody,
    context: CurrentCompany,
    db: DbSession,
) -> PrefillResultResponse:
    """Import opening share classes and shareholders from Skatteetaten's RF-1086 prefill.

    Calls ``GET /api/aksjonaerregister/v1/prefill/{aar}/{orgnr}`` using the
    company's approved Altinn 3 systembruker, parses the returned RF-1086 and
    RF-1086-U XML documents, and upserts opening capital figures and opening
    shareholder holdings for ``aar - 1`` (01.01 of ``aar``).

    **A key's request always waits for its person** (``key_send``): 202
    ``approval_pending``.

    Refusals: 503 ``aksjonaer_submission_not_available``; 409
    ``system_user_not_approved``; 409 ``aksjonaer_prefill_not_found`` when
    Skatteetaten has no prior filing for this company; 502 ``aksjonaer_remote``.
    Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    company = context.company
    require_non_test_company(company, feature="Henting av prefill fra Skatteetaten (RF-1086)")
    orgnr = require_company_orgnr(
        company, feature="Aksjeeierbok og aksjonærregisteroppgaven (RF-1086)"
    )
    settings = get_settings()
    if not is_submission_available(settings):
        raise AksjonaerSubmissionNotAvailableError(
            "Innsending og prefill for aksjonærregisteroppgaven er ikke satt opp i denne "
            "installasjonen."
        )

    sysuser = await systemuser_service.approved_for_resource(
        db, company, systemregister.AKSJONAERREGISTER_RESOURCE
    )
    if sysuser is None:
        raise SystemUserNotApprovedError(
            "Selskapet har ikke en godkjent Altinn-systembruker for aksjonærregisteroppgaven "
            "ennå. Opprett og godkjenn systembrukeren under Innstillinger for selskapet."
        )

    company_id = company.id
    membership_id = context.membership.id
    actor_user_id = context.membership.user_id
    session_id = context.session.id if context.session is not None else None
    agent_key_id = context.agent_key.id if context.agent_key is not None else None
    sysuser_external_ref = sysuser.external_ref
    await release_db_before_io(db)
    try:
        token = await _call_get_token_provider().get_access_token(
            [ske_aksjonaer.SCOPE],
            systemuser_org=orgnr,
            external_ref=sysuser_external_ref,
        )
        oppgave_status, docs = await ske_aksjonaer.fetch_all_prefill(
            token, year=body.aar, orgnr=orgnr, settings=settings
        )
    except (MaskinportenError, ske_aksjonaer.SkatteetatenAksjonaerError) as err:
        logger.exception("RF-1086 prefill failed for company %s year %s", company_id, body.aar)
        detail = (
            err.user_message()
            if isinstance(err, ske_aksjonaer.SkatteetatenAksjonaerError)
            else "Klarte ikke å hente tilgangstoken fra Maskinporten for systembrukeren."
        )
        raise AksjonaerRemoteError(detail) from err

    if not docs:
        raise AksjonaerPrefillNotFoundError(
            f"Skatteetaten har ingen tidligere aksjonærregisteroppgave å hente for {body.aar}. "
            "For nystiftede selskaper legger du inn aksjeklassen og stiftelsen direkte."
        )

    parsed = xmlwriter.parse_prefill_documents(
        [(doc.aksjeklasse, doc.dokument) for doc in docs],
        for_year=body.aar,
        expected_orgnr=orgnr,
    )
    # Re-lock User -> Company and re-verify live session/key, membership, 2FA,
    # company open/non-test/orgnr, and systembruker approval before writing.
    fresh_company, _, _ = await lock_company_for_aksjonaer_write(
        db,
        company_id=company_id,
        membership_id=membership_id,
        user_id=actor_user_id,
        session_id=session_id,
        agent_key_id=agent_key_id,
        feature="Henting av prefill fra Skatteetaten (RF-1086)",
        expected_orgnr=orgnr,
        orgnr_changed_detail=(
            "organisasjonsnummeret ble endret mens oppslaget mot Skatteetaten pågikk. Prøv igjen."
        ),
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
    class_count, holder_count = await service.import_prefill(
        db, company=fresh_company, parsed=parsed
    )
    return PrefillResultResponse(
        company_id=fresh_company.id,
        year=body.aar,
        oppgave_status=oppgave_status,
        share_classes_imported=class_count,
        shareholders_imported=holder_count,
    )


@router.post(
    "/companies/{company_id}/aksjonaer/hent-fra-register",
    openapi_extra=key_write("hente aksjekapital og roller fra Brønnøysundregistrene"),
)
async def fetch_aksjonaer_from_register(
    context: CurrentCompany,
    db: DbSession,
    body: RegisterPrefillBody | None = None,
) -> RegisterPrefillImportResponse:
    """Fetch share capital, share count, par value, founding date, and roles from Enhetsregisteret.

    Reads public open data from Brønnøysundregistrene (Enhetsregisteret) for the
    active company's organisasjonsnummer, updates the cached register snapshot,
    and returns structured prefill data for ``/aksjonaer/`` (``aksjekapital``,
    ``antallAksjer``, derived ``pålydende``, ``stiftelsesdato``, and active
    ``STYR``/``DAGL`` role candidates without birth dates).

    Use this especially for a newly founded aksjeselskap (AS) where Skatteetaten
    has no prior-year RF-1086 prefill yet, or before connecting an Altinn 3
    systembruker. Enhetsregisteret does not hold shareholders, >25 % ownership
    counts, multiple share classes, or paid-in share premium (``overkurs``), so
    shareholders and share splits must still be confirmed by a person.

    When ``opprett_aksjeklasse`` is true and the company has no share classes
    yet, Myntos creates ``01 Ordinære aksjer`` idempotently: with zero opening
    balances if ``stiftelsesdato`` falls in ``aar`` (so the founding capital is
    recorded as a ``stiftelse`` event), or with opening balances from
    Enhetsregisteret for ``aar - 1`` when founded earlier with exact NOK par
    value.

    Refusals: 404 ``unit_not_found``; 410 ``unit_deleted``; 502
    ``register_unavailable``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    company = context.company
    require_non_test_company(company, feature="Henting av aksjekapital fra Enhetsregisteret")
    orgnr = require_company_orgnr(
        company, feature="Aksjeeierbok og aksjonærregisteroppgaven (RF-1086)"
    )
    req = body or RegisterPrefillBody()
    year = req.aar if req.aar is not None else _default_year(_call_today())
    company_id = company.id
    membership_id = context.membership.id
    actor_user_id = context.membership.user_id
    session_id = context.session.id if context.session is not None else None
    agent_key_id = context.agent_key.id if context.agent_key is not None else None

    await release_db_before_io(db)
    unit = await brreg.lookup_unit(orgnr)
    roles: list[brreg.Role] | None = None
    with contextlib.suppress(brreg.BrregError):
        roles = await brreg.fetch_roles(orgnr, parent_orgnr=unit.parent_orgnr)

    # Re-lock User -> Company in canonical order and re-verify active caller,
    # session/agent-key, membership, 2FA, open non-test company, and orgnr
    # before writing the register snapshot or auto-creating class 01.
    fresh_company, _, _ = await lock_company_for_aksjonaer_write(
        db,
        company_id=company_id,
        membership_id=membership_id,
        user_id=actor_user_id,
        session_id=session_id,
        agent_key_id=agent_key_id,
        feature="Henting av aksjekapital fra Enhetsregisteret",
        expected_orgnr=orgnr,
    )

    unit_response = RegisteredUnitResponse(**asdict(unit))
    role_responses = None if roles is None else [_role_to_response(role) for role in roles]
    snapshot = await ledger_service.store_register_snapshot(
        db,
        company=fresh_company,
        unit=unit_response.model_dump(mode="json"),
        roles=(
            None
            if role_responses is None
            else [item.model_dump(mode="json") for item in role_responses]
        ),
    )

    prefill = register_prefill.build_register_prefill(
        unit=snapshot.unit,
        roles=snapshot.roles,
        fetched_at=as_utc(snapshot.fetched_at),
        year=year,
    )

    created_sc: ShareClass | None = None
    share_class_created = False
    if req.opprett_aksjeklasse:
        # Canonical Company FOR UPDATE is already held above so concurrent
        # auto-setup calls serialize idempotently instead of raising 409.
        existing_classes = await service.list_share_classes(
            db, fresh_company, populate_existing=True
        )
        existing_01 = next((c for c in existing_classes if c.code == "01"), None)
        if existing_01 is not None:
            created_sc = existing_01
        elif not existing_classes:
            try:
                if (
                    not prefill.newly_founded_in_year
                    and (prefill.established_on is None or prefill.established_on.year < year)
                    and prefill.share_capital is not None
                    and prefill.currency == "NOK"
                    and prefill.shares is not None
                    and prefill.shares > 0
                    and prefill.par_value is not None
                    and prefill.par_value_exact
                ):
                    created_sc = await service.create_share_class(
                        db,
                        company=fresh_company,
                        code="01",
                        name="Ordinære aksjer",
                        opening_year=year - 1,
                        opening_shares=prefill.shares,
                        opening_par_value=prefill.par_value,
                        opening_share_capital=prefill.share_capital,
                        opening_paid_in_capital=prefill.share_capital,
                        opening_paid_in_premium=Decimal("0.00"),
                    )
                else:
                    created_sc = await service.create_share_class(
                        db,
                        company=fresh_company,
                        code="01",
                        name="Ordinære aksjer",
                    )
                share_class_created = True
            except DuplicateShareClassError:
                raced_classes = await service.list_share_classes(
                    db, fresh_company, populate_existing=True
                )
                created_sc = next((c for c in raced_classes if c.code == "01"), None)

    return RegisterPrefillImportResponse(
        company_id=fresh_company.id,
        year=year,
        register_prefill=_register_prefill_response(prefill),
        share_class_created=share_class_created,
        share_class=_share_class_response(created_sc) if created_sc is not None else None,
    )


@router.post(
    "/companies/{company_id}/aksjonaer/importer-xml",
    openapi_extra=key_write("importere fjorårets aksjonærregisteroppgave fra XML"),
)
async def import_aksjonaer_xml(
    context: CurrentCompany,
    db: DbSession,
    files: Annotated[list[UploadFile], File()],
    aar: Annotated[int | None, Form(ge=2000, le=2100)] = None,
) -> PrefillResultResponse:
    """Import opening share classes and shareholders from uploaded RF-1086 XML or ZIP files.

    Use this when switching from another accounting or årsoppgjør program, or
    when importing last year's filed RF-1086 / RF-1086-U XML documents from
    Altinn without going through Skatteetaten's live prefill API. Accepts one
    or more ``.xml`` files (Hovedskjema RF-1086 and/or Underskjema RF-1086-U) or
    a ``.zip`` archive containing them.

    Automatically detects whether each XML is a filed prior-year return
    (``Inntektsar < aar``, reading closing figures as 01.01 opening balances
    for ``aar``) or a Skatteetaten prefill for ``aar`` (reading ``Fjoraret``
    fields). Rejects files belonging to another organisasjonsnummer or
    containing DTD/ENTITY declarations.

    Refusals: 422 ``invalid_aksjonaer_data`` for invalid XML/ZIP, mismatched
    orgnr, or no RF-1086 documents found. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    company = context.company
    target_year = aar if aar is not None else _default_year(_call_today())

    max_total_bytes = 25 * 1024 * 1024
    max_files = 200
    if len(files) > max_files:
        raise InvalidAksjonaerDataError(f"du kan laste opp høyst {max_files} filer om gangen.")
    raw_uploads: list[tuple[str, bytes]] = []
    total_bytes = 0
    for upload in files:
        remaining = max_total_bytes - total_bytes
        if remaining <= 0:
            raise InvalidAksjonaerDataError(
                "Opplastede filer overstiger maksgrensen på 25 MB samlet."
            )
        content = await read_upload_capped(upload, max_bytes=remaining)
        total_bytes += len(content)
        if total_bytes > max_total_bytes:
            raise InvalidAksjonaerDataError(
                "Opplastede filer overstiger maksgrensen på 25 MB samlet."
            )
        raw_uploads.append((upload.filename or "rf1086.xml", content))

    xml_docs = xmlwriter.extract_xml_documents_from_uploads(raw_uploads)
    parsed = xmlwriter.parse_prefill_documents(
        xml_docs,
        for_year=target_year,
        expected_orgnr=company.orgnr,
        strict=True,
    )
    if not parsed.share_classes and not parsed.shareholders:
        raise InvalidAksjonaerDataError(
            "Fant ingen gyldige RF-1086- eller RF-1086-U-skjemaer i de opplastede filene."
        )

    class_count, holder_count = await service.import_prefill(db, company=company, parsed=parsed)
    return PrefillResultResponse(
        company_id=company.id,
        year=target_year,
        oppgave_status="xml_import",
        share_classes_imported=class_count,
        shareholders_imported=holder_count,
    )

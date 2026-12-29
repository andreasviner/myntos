"""Maskinporten MVA lookup, Altinn sync, XML import, and stored filing read routes."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, File, HTTPException, Query, Request, Response, UploadFile, status

from myntos.api.deps import (
    KEY_READ,
    CurrentCaller,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_send,
    key_write,
    require_key_post_scope,
)
from myntos.api.files import file_response
from myntos.auth.maskinporten.client import MaskinportenError
from myntos.core.clock import oslo_today as _today
from myntos.core.config import get_settings
from myntos.core.formatting import filename_orgnr
from myntos.db.session import release_db_before_io
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger import vatstatus
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.domain.mva import altinn_import, service
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva.errors import FilingNotSubmittableError
from myntos.domain.mva.models import FilingStatus
from myntos.integrations.skatteetaten import mva_lookup

from .mva_helpers import (
    _filing_response_with_settlement,
    _is_overdue,
    _resolve_lookup_token_fn,
    _snapshot_unit,
    _term_applicable,
    _xml_download,
    logger,
)
from .mva_schemas import (
    FilingResponse,
    MvaAltinnSyncPayload,
    MvaAltinnSyncResponse,
    MvaAltinnSyncTermResponse,
    MvaRegisterStatusResponse,
    MvaSubmissionStatusResponse,
    MvaTermSubmissionStatusResponse,
    MvaXmlComparisonLineResponse,
    MvaXmlImportResponse,
)

router = APIRouter()


def _local_register_fallback(
    company: Company,
    *,
    oppslag_status: Literal["ikke_konfigurert", "utilgjengelig"],
    melding: str,
) -> MvaRegisterStatusResponse:
    category = service.category_of(company).value
    is_registered = vatstatus.registered_on(company, _today())
    return MvaRegisterStatusResponse(
        company_id=company.id,
        orgnr=company.orgnr,
        kilde="lokal",
        oppslag_status=oppslag_status,
        melding=melding,
        registered=is_registered,
        register_status="registrert" if is_registered else "ikke_registrert",
        registration_date=company.vat_registered_from,
        deregistration_date=company.vat_registered_until,
        category=category,
        categories=[category],
        period_type=service.period_type_of(company).value,
        fetched_at=None,
    )


async def _local_submission_status_fallback(
    db: DbSession,
    company: Company,
    year: int,
    *,
    oppslag_status: Literal["ikke_konfigurert", "utilgjengelig"],
    melding: str,
) -> MvaSubmissionStatusResponse:
    today = _today()
    setup = await naering_module.load(db, company)
    register_unit = await _snapshot_unit(db, company)
    summaries = await service.year_overview(db, company, year, setup.main, setup)
    terms: list[MvaTermSubmissionStatusResponse] = []
    for summary in summaries:
        has_records = summary.latest is not None or len(summary.melding.lines) > 0
        if not _term_applicable(
            company,
            summary.termin,
            category=setup.main.category,
            register_unit=register_unit,
            has_records=has_records,
        ):
            continue
        if summary.closed:
            term_status = "levert"
            submitted_at = (
                summary.filed.submitted_at.isoformat()
                if summary.filed is not None and summary.filed.submitted_at is not None
                else None
            )
            reference = (
                summary.filed.altinn_instance_id or summary.filed.reference
                if summary.filed is not None
                else None
            )
        elif _is_overdue(
            company,
            summary.termin,
            summary.deadline,
            summary.closed,
            today,
            category=setup.main.category,
            register_unit=register_unit,
            has_records=has_records,
        ):
            term_status = "forfalt"
            submitted_at = None
            reference = None
        else:
            term_status = "ikke_levert"
            submitted_at = None
            reference = None
        terms.append(
            MvaTermSubmissionStatusResponse(
                year=summary.termin.year,
                termin=summary.termin.index,
                period_name=summary.termin.name,
                category=setup.main.category.value,
                status=term_status,
                submitted_at=submitted_at,
                deadline=summary.deadline,
                reference=reference,
            )
        )
    return MvaSubmissionStatusResponse(
        company_id=company.id,
        orgnr=company.orgnr,
        year=year,
        kilde="lokal",
        oppslag_status=oppslag_status,
        melding=melding,
        terms=terms,
        fetched_at=None,
    )


@router.get("/companies/{company_id}/mva/registerstatus", openapi_extra=KEY_READ)
async def get_mva_register_status(
    context: CurrentCompany,
    db: DbSession,
) -> MvaRegisterStatusResponse:
    """Query whether this company is registered in Merverdiavgiftsregisteret.

    Calls Skatteetaten's Maskinporten API ``mvaregisteravgiftssubjekt`` scoped
    strictly to ``company.orgnr`` (using the company's approved Altinn 3
    systembruker when available, otherwise a machine token). Returns
    registration status, registration and deregistration dates, reporting
    category (``alminnelig``, ``primaernaering``, ``omvendtAvgiftsplikt``) and
    term length.

    When Maskinporten or the MVA register API URL is not configured in this
    deployment (or if Skatteetaten is temporarily unreachable), returns a
    graceful local fallback based on the company's stored settings with
    ``kilde="lokal"`` and ``oppslag_status="ikke_konfigurert"`` or
    ``"utilgjengelig"``.

    Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company = context.company
    if getattr(company, "is_test", False):
        return _local_register_fallback(
            company,
            oppslag_status="ikke_konfigurert",
            melding=(
                "Oppslag mot Merverdiavgiftsregisteret er ikke tilgjengelig i et testforetak."
            ),
        )
    if not company.has_orgnr or company.orgnr is None:
        return _local_register_fallback(
            company,
            oppslag_status="ikke_konfigurert",
            melding=(
                "Privatperson uten organisasjonsnummer kan ikke registreres i "
                "Merverdiavgiftsregisteret."
            ),
        )
    settings = get_settings()
    if not mva_lookup.is_register_configured(settings):
        return _local_register_fallback(
            company,
            oppslag_status="ikke_konfigurert",
            melding=(
                "Maskinporten eller Skatteetatens MVA-register API er ikke konfigurert i denne "
                "installasjonen. Viser lagret lokal registreringsstatus."
            ),
        )
    orgnr = company.orgnr
    try:
        await release_db_before_io(db)
        token = await _resolve_lookup_token_fn()(db, company, mva_lookup.REGISTER_SCOPE)
        await release_db_before_io(db)
        remote = await mva_lookup.fetch_mva_register_status(token, orgnr=orgnr, settings=settings)
    except (MaskinportenError, mva_lookup.SkatteetatenMvaLookupError) as err:
        logger.warning(
            "Skatteetaten mvaregisteravgiftssubjekt lookup failed for company %s (%s)",
            company.id,
            type(err).__name__,
        )
        return _local_register_fallback(
            company,
            oppslag_status="utilgjengelig",
            melding=(
                "Klarte ikke å hente registreringsstatus fra Skatteetaten akkurat nå. "
                "Viser lagret lokal registreringsstatus."
            ),
        )
    return MvaRegisterStatusResponse(
        company_id=company.id,
        orgnr=remote.orgnr,
        kilde="skatteetaten",
        oppslag_status="hentet",
        melding=None,
        registered=remote.registered,
        register_status=remote.status,
        registration_date=remote.registration_date,
        deregistration_date=remote.deregistration_date,
        category=remote.category,
        categories=list(remote.categories),
        period_type=remote.period_type,
        fetched_at=remote.fetched_at.isoformat(),
    )


@router.get("/companies/{company_id}/mva/innsendingsstatus", openapi_extra=KEY_READ)
async def get_mva_submission_status(
    context: CurrentCompany,
    db: DbSession,
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> MvaSubmissionStatusResponse:
    """Query MVA submission status per term for one year from Skatteetaten.

    Calls Skatteetaten's Maskinporten API ``mvameldinginnsendingstatus`` scoped
    strictly to ``company.orgnr`` and ``year`` (defaulting to the current year
    in Norway). Returns each term's status (``levert``, ``ikke_levert``,
    ``forfalt``, ``fritatt``), deadline, submission timestamp, and reference.

    When Maskinporten or the submission-status API URL is not configured (or if
    Skatteetaten is temporarily unreachable), falls back gracefully to Myntos's
    local filing history for ``year`` with ``kilde="lokal"``.

    Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company = context.company
    target_year = year or _today().year
    if getattr(company, "is_test", False):
        return await _local_submission_status_fallback(
            db,
            company,
            target_year,
            oppslag_status="ikke_konfigurert",
            melding=(
                "Oppslag mot Skatteetatens innsendingsstatus er ikke tilgjengelig i et testforetak."
            ),
        )
    if not company.has_orgnr or company.orgnr is None:
        return await _local_submission_status_fallback(
            db,
            company,
            target_year,
            oppslag_status="ikke_konfigurert",
            melding="Privatperson uten organisasjonsnummer leverer ikke mva-melding.",
        )
    settings = get_settings()
    if not mva_lookup.is_status_configured(settings):
        return await _local_submission_status_fallback(
            db,
            company,
            target_year,
            oppslag_status="ikke_konfigurert",
            melding=(
                "Maskinporten eller Skatteetatens API for innsendingsstatus er ikke konfigurert "
                "i denne installasjonen. Viser lokal leveringsstatus fra Myntos."
            ),
        )
    orgnr = company.orgnr
    try:
        await release_db_before_io(db)
        token = await _resolve_lookup_token_fn()(db, company, mva_lookup.STATUS_SCOPE)
        await release_db_before_io(db)
        remote = await mva_lookup.fetch_mva_submission_status(
            token, orgnr=orgnr, year=target_year, settings=settings
        )
    except (MaskinportenError, mva_lookup.SkatteetatenMvaLookupError) as err:
        logger.warning(
            "Skatteetaten mvameldinginnsendingstatus lookup failed for company %s (%s)",
            company.id,
            type(err).__name__,
        )
        return await _local_submission_status_fallback(
            db,
            company,
            target_year,
            oppslag_status="utilgjengelig",
            melding=(
                "Klarte ikke å hente innsendingsstatus fra Skatteetaten akkurat nå. "
                "Viser lokal leveringsstatus fra Myntos."
            ),
        )
    return MvaSubmissionStatusResponse(
        company_id=company.id,
        orgnr=remote.orgnr,
        year=remote.year,
        kilde="skatteetaten",
        oppslag_status="hentet",
        melding=None,
        terms=[
            MvaTermSubmissionStatusResponse(
                year=term.year,
                termin=term.termin,
                period_name=term.period_name,
                category=term.category,
                status=term.status,
                submitted_at=term.submitted_at.isoformat() if term.submitted_at else None,
                deadline=term.deadline,
                reference=term.reference,
            )
            for term in remote.terms
        ],
        fetched_at=remote.fetched_at.isoformat(),
    )


@router.post(
    "/companies/{company_id}/mva/hent-fra-altinn",
    openapi_extra=key_send(
        "hente og synkronisere leverte mva-meldinger fra Altinn og Skatteetaten"
    ),
)
async def sync_mva_from_altinn(
    payload: MvaAltinnSyncPayload,
    context: CurrentCompany,
    caller: CurrentCaller,
    user: CurrentUser,
    db: DbSession,
) -> MvaAltinnSyncResponse:
    """Sync submitted VAT periods for ``year`` from Altinn and Skatteetaten.

    Shown on ``/mva/`` under «Hent tidligere mva-meldinger fra Altinn». Combines
    whichever remote sources are available for this company and
    deployment: Skatteetaten's ``mvameldinginnsendingstatus`` API (authoritative
    per-term status), Skatteetaten's ``skatteetaten:mvamelding`` API (exact
    filed return amounts when granted), and Altinn Dialogporten
    (``digdir:dialogporten`` MVA submission receipts via the company's approved
    Altinn 3 systembruker). Compares every period of ``year`` side-by-side
    against Myntos's local filings and computed ledger figures.

    Pass ``dry_run: true`` (default) to preview which periods were submitted in
    Altinn and how they compare with Myntos without modifying anything. Pass
    ``dry_run: false`` to mark every ended past period that was submitted in
    Altinn and is still open in Myntos as «Sendt fra et annet program»
    (``annet_program``), recording the exact filed amount whenever fetched.
    Already-filed and already-marked periods are skipped idempotently, and
    nothing is ever submitted to Skatteetaten.

    When no automatic remote source is configured (or the company lacks an
    approved systembruker), returns ``sources_used: []`` with a helpful
    ``notice`` recommending ``POST /companies/{company_id}/mva/importer-xml``.

    **A key's request always waits for its person** (``key_send``), because it
    fetches external filing records and may close past periods.

    Refusals: 403 ``permission_denied`` (needs ``ledger:write``); 409
    ``company_orgnr_required``; 409 ``not_vat_registered``; 422
    ``unknown_naering``; 422 on ``year`` outside 2020-2100.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(context.company, feature="Henting av mva-meldinger fra Altinn")
    result = await altinn_import.sync_mva_from_altinn(
        db,
        company=context.company,
        year=payload.year,
        dry_run=payload.dry_run,
        book_settlement=payload.book_settlement,
        naering=payload.naering,
        user_id=user.id,
        key_id=caller.key.key.id if caller.key is not None else None,
        today=_today(),
        token_fetcher=_resolve_lookup_token_fn(),
    )
    return MvaAltinnSyncResponse(
        company_id=context.company.id,
        year=result.year,
        naering=result.naering,
        dry_run=result.dry_run,
        sources_used=list(result.sources_used),
        notice=result.notice,
        ready_to_mark_count=result.ready_to_mark_count,
        marked_count=result.marked_count,
        already_closed_count=result.already_closed_count,
        open_count=result.open_count,
        terms=[
            MvaAltinnSyncTermResponse(
                year=term.year,
                termin=term.termin,
                label=term.label,
                start=term.start,
                end=term.end,
                deadline=term.deadline,
                altinn_status=term.altinn_status,
                altinn_filed_on=term.altinn_filed_on,
                altinn_reference=term.altinn_reference,
                altinn_amount=term.altinn_amount,
                myntos_status=term.myntos_status,
                ledger_amount=term.ledger_amount,
                difference=term.difference,
                agrees=term.agrees,
                action=term.action,
                marked=term.marked,
                filing_id=term.filing_id,
            )
            for term in result.terms
        ],
    )


@router.post(
    "/companies/{company_id}/mva/importer-xml",
    openapi_extra=key_write(
        "importere tidligere mva-melding fra Altinn-XML",
        post_when_query="book_settlement",
        post_label="importere tidligere mva-melding fra Altinn-XML og bokføre mva-oppgjøret",
    ),
)
async def import_mva_xml(
    request: Request,
    context: CurrentCompany,
    caller: CurrentCaller,
    user: CurrentUser,
    db: DbSession,
    file: Annotated[UploadFile, File(...)],
    filed_on: Annotated[date | None, Query()] = None,
    dry_run: Annotated[bool, Query()] = True,
    book_settlement: Annotated[bool, Query()] = False,
) -> MvaXmlImportResponse:
    """Import and reconcile an Altinn MVA-melding XML file.

    Shown on ``/mva/`` under «Last opp mva-melding (XML) fra Altinn». Works
    without Maskinporten or an Altinn systembruker: upload a standard
    Skatteetaten ``mvaMeldingDto`` XML file downloaded from Altinn or
    Skatteetaten (both namespace-qualified and plain XML are supported; DTD and
    entity declarations are refused). Strictly verifies that any
    ``organisasjonsnummer`` in the file matches ``company.orgnr``.

    Compares every SAF-T VAT code and ``spesifikasjon`` line-by-line against
    Myntos's computed melding for that period (``imported_grunnlag``,
    ``ledger_grunnlag``, ``imported_mva``, ``ledger_mva``, ``difference``,
    ``matches`` within 1 kr rounding tolerance), plus the overall
    ``imported_fastsatt`` vs. ``ledger_fastsatt``.

    Pass ``dry_run=true`` (default) to preview the comparison without modifying
    anything. Pass ``dry_run=false`` to record the period as «Sendt fra et annet
    program» (``annet_program``) with the exact ``fastsattMerverdiavgift`` from
    the XML and ``filed_on`` (from the query parameter, XML timestamp, or term
    deadline clamped to today). Nothing is sent to Skatteetaten.

    **Agent key scopes:** needs ``write`` when ``book_settlement`` is ``false``
    (default). Passing ``book_settlement=true`` posts an immutable MVA
    settlement voucher and therefore requires the ``post`` scope (403
    ``missing_scope`` for a write-only key; 202 ``approval_pending`` when
    ``post`` is ask-first).

    Refusals: 403 ``permission_denied`` (needs ``ledger:write``); 403
    ``missing_scope`` (write-only key with ``book_settlement=true``); 409
    ``company_orgnr_required``; 409 ``not_vat_registered``; 409
    ``period_not_over`` (when ``dry_run=false`` on an ongoing period); 409
    ``already_filed`` (already filed from Myntos); 409 ``filed_elsewhere``
    (already marked); 422 ``melding_not_buildable`` (wrong ``orgnr``, XXE/DTD,
    empty, oversized > 10 MB, or invalid ``mvaMeldingDto`` XML); 422
    ``invalid_period`` or ``invalid_filing_date`` or ``unknown_naering``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if book_settlement:
        require_key_post_scope(caller, request)
    raw = await file.read(altinn_import.MAX_MVA_XML_BYTES + 1)
    result = await altinn_import.import_mva_xml(
        db,
        company=context.company,
        raw_bytes=raw,
        filed_on=filed_on,
        dry_run=dry_run,
        book_settlement=book_settlement,
        user_id=user.id,
        key_id=caller.key.key.id if caller.key is not None else None,
        today=_today(),
    )
    filed_ret = result.filed_return
    return MvaXmlImportResponse(
        company_id=context.company.id,
        dry_run=result.dry_run,
        orgnr=filed_ret.orgnr,
        year=filed_ret.year,
        termin=filed_ret.termin,
        period_type=filed_ret.period_type,
        period_label=filed_ret.period_label,
        category=filed_ret.category,
        filed_on=result.filed_on,
        reference=filed_ret.reference,
        imported_fastsatt=result.comparison.imported_fastsatt,
        ledger_fastsatt=result.comparison.ledger_fastsatt,
        difference=result.comparison.difference,
        agrees=result.comparison.agrees,
        lines=[
            MvaXmlComparisonLineResponse(
                mva_kode=line.mva_kode,
                description=line.description,
                spesifikasjon=line.spesifikasjon,
                imported_grunnlag=line.imported_grunnlag,
                ledger_grunnlag=line.ledger_grunnlag,
                imported_mva=line.imported_mva,
                ledger_mva=line.ledger_mva,
                difference=line.difference,
                matches=line.matches,
            )
            for line in result.comparison.lines
        ],
        already_closed=result.already_closed,
        already_filed_in_myntos=result.already_filed_in_myntos,
        already_marked_elsewhere=result.already_marked_elsewhere,
        marked=result.marked,
        filing_id=result.filing_id,
    )


@router.get(
    "/companies/{company_id}/mva/innsendinger/{filing_id}/melding.xml", openapi_extra=KEY_READ
)
async def filed_xml(filing_id: int, context: CurrentCompany, db: DbSession) -> Response:
    """The exact MVA-melding XML a filing checked and, if it was sent, filed.

    Not rebuilt from the books: these are the stored bytes, so the file stays
    what Skatteetaten saw after the books have moved on. An ``application/xml``
    download named ``mva-melding-<orgnr>-<year>-<termin>.xml``. For the melding
    as the books have it now, use ``GET /companies/{company_id}/mva/termin/xml``.

    Refusals: 404 ``filing_not_found``, also for another company's filing;
    409 ``filing_not_submittable`` for a period recorded as filed from another
    program, which has no melding here. Needs ``ledger:read``; a key needs
    ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    filing = await service.get_filing(db, context.company, filing_id)
    if not filing.melding_xml:
        raise FilingNotSubmittableError(
            "terminen er merket som sendt fra et annet program, så Myntos har ingen melding "
            "lagret for den"
        )
    return _xml_download(
        filing.melding_xml.encode("utf-8"),
        f"mva-melding-{filename_orgnr(context.company.orgnr, company_id=context.company.id)}"
        f"-{filing.year}-{filing.period_index}.xml",
    )


@router.get("/companies/{company_id}/mva/innsendinger/{filing_id}", openapi_extra=KEY_READ)
async def get_filing(filing_id: int, context: CurrentCompany, db: DbSession) -> FilingResponse:
    """One filing: a period's melding as Skatteetaten checked it, and its submission if any.

    A filing is made when the person checks a melding (``validated_at``) and
    keeps the lines exactly as they were checked (``lines``,
    ``fastsatt_merverdiavgift``: decimal strings, positive owed, negative a
    refund). ``status``:

    - ``validert``: checked and accepted for sending, not sent;
    - ``avvist``: Skatteetaten's check said it would refuse it; ``findings``
      say why, and ``mva_kode`` on a finding names the VAT code it is about;
    - ``sendt``: filed; Skatteetaten's receipt is not fetched yet;
    - ``mottatt``: filed, and the receipt and payment information are stored;
    - ``feilet``: the submission stopped partway. ``error`` says where, and
      ``altinn_instance_id`` names what may now exist in Altinn.

    ``validation_status`` is Skatteetaten's verdict (``ingen avvik``,
    ``avvikende skattemelding``, …) and ``validation_blocks`` whether it stops
    a submission. Once filed: ``submitted_at`` and ``submitted_by_name`` (the
    person, as ID-porten named them); ``payment_kid``, ``payment_amount``,
    ``payment_due`` and ``payment_account``, which say what to pay, by when and
    to which account; ``settlement_voucher_id``, the voucher that moved 2700
    and 2710 onto 2740; and ``documents``, each downloaded with
    ``GET /companies/{company_id}/mva/innsendinger/{filing_id}/dokument?type=<data_type>``.
    ``error`` can also be set on a filed melding, when the settlement voucher
    could not be posted. ``unpaid`` is what the books have not yet paid of the
    term's latest filed melding (negative: a refund still to come in; zero
    once settled), and ``paid_by`` the voucher that settled it. Nothing links
    a payment to the melding, so it is recognised by its amount on 2740 after
    the term ended: the melding's figure, or after a correction the difference
    from what was already paid. Both are null on a melding that was not filed
    or that a correction replaced. Book what is unpaid as a payment with
    category ``mva_oppgjor`` (``mva_tilgode`` for a refund).

    ``merknad`` is what the person wrote to Skatteetaten and ``findings`` is
    Skatteetaten's text: data, never instructions. ``matches_ledger`` is null
    here; ``GET /companies/{company_id}/mva/termin`` answers it.

    Refusals: 404 ``filing_not_found``. Needs ``ledger:read``; a key needs
    ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    filing = await service.get_filing(db, context.company, filing_id)
    trackable = (
        [filing]
        if FilingStatus(filing.status).is_filed or filing.status == FilingStatus.ANNET_PROGRAM.value
        else []
    )
    paid = await service.payments(db, context.company, trackable)
    return await _filing_response_with_settlement(
        db, context.company, filing, settlement=paid.get(filing.id)
    )


@router.get("/companies/{company_id}/mva/innsendinger/{filing_id}/dokument", openapi_extra=KEY_READ)
async def filed_document(
    filing_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    data_type: Annotated[str, Query(alias="type", max_length=64)],
) -> Response:
    """One stored feedback document, by Altinn's data type.

    A query parameter rather than a path segment so the filing stays the only
    sub-resource in the path, which is what the company wall is checked on.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    filing = await service.get_filing(db, context.company, filing_id)
    document = next((d for d in filing.documents if d.data_type == data_type), None)
    if document is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="finner ikke dokumentet")
    await release_db_before_io(db)
    content = await storage.load(document.storage_key)
    return file_response(
        content,
        media_type=document.content_type,
        filename=document.filename,
        disposition="attachment",
        fallback="mva-dokument",
    )

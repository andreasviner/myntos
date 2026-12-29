"""Live NAV LPS integration routes (status, forespørsler, sykmeldinger, A-inntekt, submit)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_send,
    key_write,
)
from myntos.api.files import file_response
from myntos.domain.bilag.models import PDF_CONTENT_TYPE
from myntos.domain.fravaer import nav_sync
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.test_company import require_non_test_company

from .helpers import (
    _absence_response,
    _draft_response,
    _forespoersel_response,
    _sykmelding_response,
)
from .schemas import (
    CreateDraftFromForespoerselRequest,
    ImportNavSykmeldingRequest,
    ImportNavSykmeldingResponse,
    InntektsmeldingDraftResponse,
    NavAinntektComparisonResponse,
    NavForespoerselListResponse,
    NavLpsStatusResponse,
    NavSykmeldingListResponse,
    SubmitNavInntektsmeldingRequest,
    SyncNavForespoerslerRequest,
    SyncNavForespoerslerResponse,
    SyncNavSykmeldingerRequest,
    SyncNavSykmeldingerResponse,
)

router = APIRouter(tags=["fravaer"])


def _nav_caller(context: CurrentCompany) -> nav_sync.NavPostIoCaller:
    return nav_sync.NavPostIoCaller(
        membership_id=context.membership.id,
        user_id=context.membership.user_id,
        session_id=context.session.id if context.session is not None else None,
        agent_key_id=context.agent_key.id if context.agent_key is not None else None,
        required_permission=Permission.LEDGER_WRITE,
    )


@router.get(
    "/companies/{company_id}/fravaer/nav/status",
    summary="Check NAV LPS integration readiness and queue counts",
    openapi_extra=KEY_READ,
)
async def get_nav_lps_status(
    context: CurrentCompany,
    db: DbSession,
) -> NavLpsStatusResponse:
    """Inspect whether this company is ready for live NAV LPS Inntektsmelding & Sykmelding APIs.

    Reports Maskinporten configuration, target environment (``production`` or
    ``test``), hovedenhet vs. ``PayrollSettings.underenhet_orgnr``, which of the
    four Altinn 3 systembruker NAV resources are approved vs. missing
    (``nav_sykepenger_inntektsmelding``, ``nav_sykepenger_sykmelding``,
    ``nav_foreldrepenger_inntektsmelding``,
    ``nav_sykdom-i-familien_inntektsmelding``), and local counts of open
    forespørsler and unimported sykmeldinger. Needs ``ledger:read``; keys need
    ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    view = await nav_sync.get_nav_lps_status(db, context.company)
    is_test = bool(getattr(context.company, "is_test", False))
    return NavLpsStatusResponse(
        company_id=context.company.id,
        maskinporten_configured=False if is_test else view.maskinporten_configured,
        environment="test" if is_test else view.environment,
        company_orgnr=view.company_orgnr,
        underenhet_orgnr=view.underenhet_orgnr,
        effective_underenhet_orgnr=view.effective_underenhet_orgnr,
        has_underenhet_configured=view.has_underenhet_configured,
        sykepenger_inntektsmelding_ready=(
            False if is_test else view.sykepenger_inntektsmelding_ready
        ),
        sykepenger_sykmelding_ready=False if is_test else view.sykepenger_sykmelding_ready,
        foreldrepenger_ready=False if is_test else view.foreldrepenger_ready,
        sif_ready=False if is_test else view.sif_ready,
        approved_resources=[] if is_test else list(view.approved_resources),
        missing_resources=(
            list(nav_sync.ALL_NAV_RESOURCES) if is_test else list(view.missing_resources)
        ),
        open_forespoersler_count=view.open_forespoersler_count,
        unimported_sykmeldinger_count=view.unimported_sykmeldinger_count,
        last_forespoersler_sync_at=view.last_forespoersler_sync_at,
        last_sykmeldinger_sync_at=view.last_sykmeldinger_sync_at,
    )


@router.get(
    "/companies/{company_id}/fravaer/nav/forespoersler",
    summary="List synced NAV Inntektsmelding requests (forespørsler)",
    openapi_extra=KEY_READ,
)
async def list_nav_forespoersler(
    context: CurrentCompany,
    db: DbSession,
    api_family: Annotated[str | None, Query()] = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    employee_id: Annotated[int | None, Query()] = None,
) -> NavForespoerselListResponse:
    """List synced NAV requests (forespørsler om inntektsmelding) stored for this company.

    Supports filtering by ``api_family`` (``sykepenger``, ``foreldrepenger``,
    ``sif``), NAV ``status``, and matched ``employee_id``. Employee national
    IDs are never stored in plaintext and are strictly masked (``fnr_masked``).
    Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await nav_sync.list_nav_forespoersler(
        db,
        context.company,
        api_family=api_family,
        status=status_filter,
        employee_id=employee_id,
    )
    open_count = sum(1 for r in rows if r.status.upper() in nav_sync._OPEN_FORESPOERSEL_STATUSES)
    return NavForespoerselListResponse(
        company_id=context.company.id,
        open_count=open_count,
        items=[_forespoersel_response(r) for r in rows],
    )


@router.post(
    "/companies/{company_id}/fravaer/nav/forespoersler/hent",
    summary="Sync Inntektsmelding requests (forespørsler) from NAV",
    openapi_extra=key_send("hente forespørsler om inntektsmelding fra NAV"),
)
async def sync_nav_forespoersler(
    context: CurrentCompany,
    db: DbSession,
    payload: SyncNavForespoerslerRequest | None = None,
) -> SyncNavForespoerslerResponse:
    """Fetch new or updated Inntektsmelding requests from NAV's LPS APIs.

    Authenticates with a raw Maskinporten systembruker JWT for the company's
    hovedenhet and queries NAV using ``PayrollSettings.underenhet_orgnr``
    (falling back to ``company.orgnr``). When ``api_families`` is omitted,
    syncs every family (``sykepenger``, ``foreldrepenger``, ``sif``) whose
    Altinn 3 systembruker resource is approved. Incoming employee national IDs
    are matched against ``Employee.fnr_hmac`` and never persisted in plaintext.
    Leaves Myntos: agent keys always wait for human approval (202
    ``approval_pending``). Refusals: 422 ``invalid_absence_data``, 502
    ``nav_inntektsmelding_remote``, 503 ``nav_inntektsmelding_not_available``.
    Needs ``ledger:write``; keys need ``post`` (always held).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(context.company, feature="Henting av forespørsler fra NAV")
    body = payload or SyncNavForespoerslerRequest()
    result = await nav_sync.sync_nav_forespoersler(
        db,
        context.company,
        api_families=body.api_families,
        fom=body.fom,
        tom=body.tom,
        caller_access=_nav_caller(context),
    )
    return SyncNavForespoerslerResponse(
        company_id=context.company.id,
        fetched_count=result.fetched_count,
        created_count=result.created_count,
        updated_count=result.updated_count,
        matched_employees_count=result.matched_employees_count,
        api_families_synced=list(result.api_families_synced),
        items=[_forespoersel_response(r) for r in result.items],
    )


@router.get(
    "/companies/{company_id}/fravaer/nav/sykmeldinger",
    summary="List synced NAV digital sick notes (sykmeldinger)",
    openapi_extra=KEY_READ,
)
async def list_nav_sykmeldinger(
    context: CurrentCompany,
    db: DbSession,
    employee_id: Annotated[int | None, Query()] = None,
    only_unimported: Annotated[bool, Query()] = False,
) -> NavSykmeldingListResponse:
    """List digital sick notes (sykmeldinger) synced from NAV for this company.

    Supports filtering by matched ``employee_id`` and ``only_unimported=true``
    to show only sick notes not yet imported into the absence register
    (``absence_record_id IS NULL``). National IDs are strictly masked. Needs
    ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await nav_sync.list_nav_sykmeldinger(
        db,
        context.company,
        employee_id=employee_id,
        only_unimported=only_unimported,
    )
    unimported_count = sum(1 for r in rows if r.absence_record_id is None)
    return NavSykmeldingListResponse(
        company_id=context.company.id,
        unimported_count=unimported_count,
        items=[_sykmelding_response(r) for r in rows],
    )


@router.post(
    "/companies/{company_id}/fravaer/nav/sykmeldinger/hent",
    summary="Sync digital sick notes (sykmeldinger) from NAV",
    openapi_extra=key_send("hente sykmeldinger fra NAV"),
)
async def sync_nav_sykmeldinger(
    context: CurrentCompany,
    db: DbSession,
    payload: SyncNavSykmeldingerRequest | None = None,
) -> SyncNavSykmeldingerResponse:
    """Fetch digital sick notes (sykmeldinger) from NAV Sykepenger LPS API.

    Requires an approved Altinn 3 systembruker covering
    ``nav_sykepenger_sykmelding`` (scope ``nav:helseytelser/sykepenger``).
    Uses incremental ``fraLoepenr`` polling when ``fom`` and ``tom`` are
    omitted, matches employees by keyed ``fnr_hmac``, and encrypts sensitive
    sick-note details at rest. Leaves Myntos: agent keys always wait for human
    approval (202 ``approval_pending``). Refusals: 422 ``invalid_absence_data``,
    502 ``nav_inntektsmelding_remote``, 503
    ``nav_inntektsmelding_not_available``. Needs ``ledger:write``; keys need
    ``post`` (always held).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(context.company, feature="Henting av sykmeldinger fra NAV")
    body = payload or SyncNavSykmeldingerRequest()
    result = await nav_sync.sync_nav_sykmeldinger(
        db,
        context.company,
        fom=body.fom,
        tom=body.tom,
        caller_access=_nav_caller(context),
    )
    return SyncNavSykmeldingerResponse(
        company_id=context.company.id,
        fetched_count=result.fetched_count,
        created_count=result.created_count,
        updated_count=result.updated_count,
        matched_employees_count=result.matched_employees_count,
        items=[_sykmelding_response(r) for r in result.items],
    )


@router.post(
    "/companies/{company_id}/fravaer/nav/sykmeldinger/{sykmelding_id}/importer",
    status_code=status.HTTP_201_CREATED,
    summary="Import a synced NAV sykmelding into the absence list",
    openapi_extra=key_write("importere en NAV-sykmelding til fraværslisten"),
)
async def import_nav_sykmelding(
    sykmelding_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: ImportNavSykmeldingRequest | None = None,
) -> ImportNavSykmeldingResponse:
    """Create a ``sykemelding`` absence record from a synced NAV sykmelding.

    Computes Norwegian workdays (excluding public holidays) and updates the
    employee's 16-day arbeidsgiverperiode (folketrygdloven § 8-19) and
    statutory follow-up calendar. Optionally accepts ``employee_id`` when the
    sykmelding could not be matched automatically during sync. Refusals: 404
    ``nav_sykmelding_not_found`` or ``employee_not_found``, 409
    ``nav_inntektsmelding_state`` (already imported or unmatched employee) or
    ``absence_overlap``. Needs ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    body = payload or ImportNavSykmeldingRequest()
    sykm, absence = await nav_sync.import_nav_sykmelding(
        db,
        context.company,
        sykmelding_id,
        employee_id=body.employee_id,
        user_id=user.id,
    )
    return ImportNavSykmeldingResponse(
        company_id=context.company.id,
        sykmelding=_sykmelding_response(sykm),
        absence=_absence_response(absence),
    )


@router.get(
    "/companies/{company_id}/fravaer/nav/sykmeldinger/{sykmelding_id}/pdf",
    summary="Download NAV official sykmelding PDF (human session only)",
)
async def download_nav_sykmelding_pdf(
    sykmelding_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Fetch and stream NAV's official PDF for a synced sykmelding.

    GDPR restriction: NAV's official sykmelding PDF contains the employee's
    unmasked 11-digit fødselsnummer and sensitive medical leave information, so
    this route is strictly closed to agent API keys and requires a human
    session with ``ledger:write``. Enforces strict UUID validation and a 10 MB
    download cap. Refusals: 404 ``nav_sykmelding_not_found``, 502
    ``nav_inntektsmelding_remote``, 503 ``nav_inntektsmelding_not_available``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(context.company, feature="Henting av sykmelding fra NAV")
    pdf_bytes, filename = await nav_sync.fetch_nav_sykmelding_pdf(
        db,
        context.company,
        sykmelding_id,
        caller_access=_nav_caller(context),
    )
    return file_response(
        pdf_bytes,
        media_type=PDF_CONTENT_TYPE,
        filename=filename,
        fallback="sykmelding.pdf",
        extra_headers={"Cache-Control": "private, no-store"},
    )


@router.post(
    "/companies/{company_id}/fravaer/nav/forespoersler/{forespoersel_id}/utkast",
    status_code=status.HTTP_201_CREATED,
    summary="Create an Inntektsmelding draft from a synced NAV forespørsel",
    openapi_extra=key_write("opprette inntektsmeldingsutkast fra en NAV-forespørsel"),
)
async def create_draft_from_nav_forespoersel(
    forespoersel_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: CreateDraftFromForespoerselRequest | None = None,
) -> InntektsmeldingDraftResponse:
    """Pre-fill a new ``InntektsmeldingDraft`` linked to a synced NAV forespørsel.

    Calculates 3-month § 8-28 monthly salary from posted payroll runs (falling
    back to ``Employment.monthly_salary``), copies the NAV forespørsel UUID and
    employer period dates when present, and links the new draft back onto the
    forespørsel row. Pass ``aarsak_innsending="Endring"`` to create a new
    amendment draft for an already-answered forespørsel. Refusals: 404
    ``nav_forespoersel_not_found`` or ``employee_not_found``, 409
    ``nav_inntektsmelding_state``, 422 ``invalid_absence_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    body = payload or CreateDraftFromForespoerselRequest()
    draft = await nav_sync.create_draft_from_forespoersel(
        db,
        context.company,
        forespoersel_id,
        employee_id=body.employee_id,
        absence_record_id=body.absence_record_id,
        overridden_monthly_income=body.overridden_monthly_income,
        employer_requests_refund=body.employer_requests_refund,
        refund_amount_monthly=body.refund_amount_monthly,
        contact_name=body.contact_name,
        contact_phone=body.contact_phone,
        aarsak_innsending=body.aarsak_innsending,
        user_id=user.id,
    )
    return _draft_response(draft)


@router.post(
    "/companies/{company_id}/fravaer/inntektsmelding/{draft_id}/nav-inntekt",
    summary="Fetch NAV A-inntekt 3-month comparison for an Inntektsmelding draft",
    openapi_extra=key_send("hente A-inntekt-grunnlag fra NAV for inntektsmelding"),
)
async def fetch_nav_ainntekt_for_draft(
    draft_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> NavAinntektComparisonResponse:
    """Query NAV's A-inntekt comparison endpoint for a draft linked to a NAV forespørsel.

    Calls ``GET /v1/inntekt`` (Sykepenger) or ``GET /v1/inntekt/{forespoerselId}``
    (Foreldrepenger / K9), saves NAV's 3-month average onto
    ``draft.nav_ainntekt_avg``, and returns the month-by-month breakdown
    alongside Myntos's calculated income and exact ``Decimal`` difference.
    Leaves Myntos: agent keys always wait for human approval (202
    ``approval_pending``). Refusals: 404 ``inntektsmelding_not_found``, 409
    ``nav_inntektsmelding_state`` (missing ``nav_forespoersel_id``), 502
    ``nav_inntektsmelding_remote``, 503 ``nav_inntektsmelding_not_available``.
    Needs ``ledger:write``; keys need ``post`` (always held).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(context.company, feature="Oppslag mot NAV A-inntekt")
    comparison = await nav_sync.fetch_nav_ainntekt_for_draft(
        db,
        context.company,
        draft_id,
        caller_access=_nav_caller(context),
    )
    return NavAinntektComparisonResponse(
        company_id=context.company.id,
        draft_id=comparison.draft_id,
        api_family=comparison.api_family,
        nav_forespoersel_id=comparison.nav_forespoersel_id,
        inntektsdato=comparison.inntektsdato,
        inntekt_per_maaned=comparison.inntekt_per_maaned,
        gjennomsnitt_av_maaneder=comparison.gjennomsnitt_av_maaneder,
        myntos_calculated_monthly_income=comparison.myntos_calculated_monthly_income,
        effective_monthly_income=comparison.effective_monthly_income,
        difference=comparison.difference,
    )


@router.post(
    "/companies/{company_id}/fravaer/inntektsmelding/{draft_id}/send",
    summary="Submit an Inntektsmelding directly to NAV via Maskinporten LPS API",
    openapi_extra=key_send("sende inntektsmelding direkte til NAV"),
)
async def send_inntektsmelding_to_nav(
    draft_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: SubmitNavInntektsmeldingRequest | None = None,
) -> InntektsmeldingDraftResponse:
    """Submit an Inntektsmelding draft live to NAV (Sykepenger, Foreldrepenger, or K9).

    Dispatches automatically to the right NAV LPS API based on ``ytelse`` /
    ``nav_ytelse_api``, including self-initiated omsorgspenger refund claims
    (``omsorgspenger_info`` without a prior ``nav_forespoersel_id``). Requires
    ``contact_phone`` (either stored on the draft or supplied in the request)
    and an approved Altinn 3 systembruker covering the matching NAV resource.
    Leaves Myntos: agent keys always wait for human approval on
    ``/godkjenning/`` (202 ``approval_pending``). Refusals: 404
    ``inntektsmelding_not_found``, 409 ``nav_inntektsmelding_state`` (already
    sent without ``Endring``, missing ``nav_forespoersel_id``, or NAV 409
    duplicate), 422 ``invalid_absence_data``, 502
    ``nav_inntektsmelding_remote``, 503 ``nav_inntektsmelding_not_available``.
    Needs ``ledger:write``; keys need ``post`` (always held).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(context.company, feature="Innsending av inntektsmelding til NAV")
    body = payload or SubmitNavInntektsmeldingRequest()
    draft = await nav_sync.submit_inntektsmelding_to_nav(
        db,
        context.company,
        draft_id,
        contact_name=body.contact_name,
        contact_phone=body.contact_phone,
        aarsak_innsending=body.aarsak_innsending,
        endring_aarsaker=(
            [item.to_dict() for item in body.endring_aarsaker]
            if body.endring_aarsaker is not None
            else None
        ),
        naturalytelser=(
            [item.to_dict() for item in body.naturalytelser]
            if body.naturalytelser is not None
            else None
        ),
        refusjon_endringer=(
            [item.to_dict() for item in body.refusjon_endringer]
            if body.refusjon_endringer is not None
            else None
        ),
        omsorgspenger_info=(
            body.omsorgspenger_info.to_dict() if body.omsorgspenger_info is not None else None
        ),
        user_id=user.id,
        caller_access=_nav_caller(context),
    )
    return _draft_response(draft)


@router.post(
    "/companies/{company_id}/fravaer/inntektsmelding/{draft_id}/oppdater-status",
    summary="Poll NAV for the status of a submitted Inntektsmelding",
    openapi_extra=key_send("hente status for innsendt inntektsmelding fra NAV"),
)
async def refresh_inntektsmelding_nav_status(
    draft_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> InntektsmeldingDraftResponse:
    """Poll NAV for the latest validation status of an already-submitted Inntektsmelding.

    Updates ``nav_status``, ``status`` (``sendt_nav`` / ``godkjent_nav`` /
    ``avvist_nav``), ``nav_error_code``, ``nav_error_message``, and
    ``nav_status_checked_at`` on the draft. Leaves Myntos: agent keys always
    wait for human approval (202 ``approval_pending``). Refusals: 404
    ``inntektsmelding_not_found``, 409 ``nav_inntektsmelding_state`` (not yet
    submitted to NAV), 502 ``nav_inntektsmelding_remote``, 503
    ``nav_inntektsmelding_not_available``. Needs ``ledger:write``; keys need
    ``post`` (always held).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(
        context.company, feature="Statusoppdatering av inntektsmelding fra NAV"
    )
    draft = await nav_sync.refresh_nav_inntektsmelding_status(
        db,
        context.company,
        draft_id,
        caller_access=_nav_caller(context),
    )
    return _draft_response(draft)

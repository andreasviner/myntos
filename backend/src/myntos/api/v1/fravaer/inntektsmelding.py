"""NAV Inntektsmelding draft CRUD and XML/PDF export routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_write,
)
from myntos.api.files import file_response
from myntos.domain.bilag.models import PDF_CONTENT_TYPE
from myntos.domain.fravaer import service
from myntos.domain.identity.access import Permission, has_permission, require_permission

from .helpers import _draft_response
from .schemas import (
    CreateInntektsmeldingRequest,
    InntektsmeldingDraftResponse,
    InntektsmeldingListResponse,
    UpdateInntektsmeldingRequest,
)

router = APIRouter(tags=["fravaer"])


@router.get(
    "/companies/{company_id}/fravaer/inntektsmelding",
    summary="List NAV Inntektsmelding drafts",
    openapi_extra=KEY_READ,
)
async def list_inntektsmelding_drafts(
    context: CurrentCompany,
    db: DbSession,
    employee_id: Annotated[int | None, Query()] = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
) -> InntektsmeldingListResponse:
    """List NAV Inntektsmelding drafts for the company, optionally filtered by employee or status.

    Employee national IDs are strictly masked (``fnr_masked``) in JSON responses.
    Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_inntektsmelding_drafts(
        db,
        context.company,
        employee_id=employee_id,
        status=status_filter,
    )
    return InntektsmeldingListResponse(
        company_id=context.company.id,
        items=[_draft_response(r) for r in rows],
    )


@router.post(
    "/companies/{company_id}/fravaer/inntektsmelding",
    status_code=status.HTTP_201_CREATED,
    summary="Generate a NAV Inntektsmelding draft",
    openapi_extra=key_write("opprette et utkast til NAV-inntektsmelding"),
)
async def create_inntektsmelding_draft(
    payload: CreateInntektsmeldingRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> InntektsmeldingDraftResponse:
    """Generate a NAV Inntektsmelding draft from the employee's last 3 posted payroll months.

    Computes ``calculated_monthly_income`` per folketrygdloven § 8-28 by averaging
    the 3 calendar months prior to ``first_absence_day`` from posted
    ``PayrollRunLine`` rows (adding back June ``vacation_deduction`` so holiday
    pay settlement does not skew the basis). Falls back cleanly to
    ``Employment.monthly_salary`` with an explicit ``income_basis_note`` when
    fewer than 3 posted runs exist. For ``sykepenger``, defaults
    ``employer_period_start``/``end`` to the 16-day arbeidsgiverperiode starting
    on ``first_absence_day``. Refusals: 404 ``employee_not_found`` or
    ``absence_not_found``, 422 ``invalid_absence_data``. Needs ``ledger:write``;
    keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.create_inntektsmelding_draft(
        db,
        company=context.company,
        employee_id=payload.employee_id,
        ytelse=payload.ytelse,
        first_absence_day=payload.first_absence_day,
        absence_record_id=payload.absence_record_id,
        employer_period_start=payload.employer_period_start,
        employer_period_end=payload.employer_period_end,
        overridden_monthly_income=payload.overridden_monthly_income,
        employer_requests_refund=payload.employer_requests_refund,
        refund_amount_monthly=payload.refund_amount_monthly,
        naturalytelser_dropped_monthly=payload.naturalytelser_dropped_monthly,
        nav_forespoersel_id=payload.nav_forespoersel_id,
        contact_name=payload.contact_name,
        contact_phone=payload.contact_phone,
        aarsak_innsending=payload.aarsak_innsending,
        endring_aarsaker=(
            [item.to_dict() for item in payload.endring_aarsaker]
            if payload.endring_aarsaker is not None
            else None
        ),
        naturalytelser=(
            [item.to_dict() for item in payload.naturalytelser]
            if payload.naturalytelser is not None
            else None
        ),
        refusjon_endringer=(
            [item.to_dict() for item in payload.refusjon_endringer]
            if payload.refusjon_endringer is not None
            else None
        ),
        user_id=user.id,
    )
    return _draft_response(row)


@router.get(
    "/companies/{company_id}/fravaer/inntektsmelding/{draft_id}",
    summary="Get one NAV Inntektsmelding draft",
    openapi_extra=KEY_READ,
)
async def get_inntektsmelding_draft(
    draft_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> InntektsmeldingDraftResponse:
    """Return one NAV Inntektsmelding draft scoped strictly to ``company_id``.

    Returns 404 ``inntektsmelding_not_found`` when ``draft_id`` does not exist
    or belongs to another company. Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    row = await service.get_inntektsmelding_draft(db, context.company, draft_id)
    return _draft_response(row)


@router.patch(
    "/companies/{company_id}/fravaer/inntektsmelding/{draft_id}",
    summary="Update a NAV Inntektsmelding draft",
    openapi_extra=key_write("oppdatere et utkast til NAV-inntektsmelding"),
)
async def update_inntektsmelding_draft(
    draft_id: int,
    payload: UpdateInntektsmeldingRequest,
    context: CurrentCompany,
    db: DbSession,
) -> InntektsmeldingDraftResponse:
    """Update income override, employer period, refund settings, or status on an Inntektsmelding.

    Supports transitioning ``status`` between ``utkast``, ``klar``, and
    ``sendt_manuelt`` once uploaded to Altinn / nav.no. Refusals: 404
    ``inntektsmelding_not_found``, 422 ``invalid_absence_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.update_inntektsmelding_draft(
        db,
        company=context.company,
        draft_id=draft_id,
        employer_period_start=payload.employer_period_start,
        employer_period_end=payload.employer_period_end,
        clear_employer_period=payload.clear_employer_period,
        overridden_monthly_income=payload.overridden_monthly_income,
        clear_overridden_monthly_income=payload.clear_overridden_monthly_income,
        employer_requests_refund=payload.employer_requests_refund,
        refund_amount_monthly=payload.refund_amount_monthly,
        naturalytelser_dropped_monthly=payload.naturalytelser_dropped_monthly,
        status=payload.status,
        nav_forespoersel_id=payload.nav_forespoersel_id,
        clear_nav_forespoersel_id=payload.clear_nav_forespoersel_id,
        contact_name=payload.contact_name,
        contact_phone=payload.contact_phone,
        aarsak_innsending=payload.aarsak_innsending,
        endring_aarsaker=(
            [item.to_dict() for item in payload.endring_aarsaker]
            if payload.endring_aarsaker is not None
            else None
        ),
        naturalytelser=(
            [item.to_dict() for item in payload.naturalytelser]
            if payload.naturalytelser is not None
            else None
        ),
        refusjon_endringer=(
            [item.to_dict() for item in payload.refusjon_endringer]
            if payload.refusjon_endringer is not None
            else None
        ),
    )
    return _draft_response(row)


@router.get(
    "/companies/{company_id}/fravaer/inntektsmelding/{draft_id}/xml",
    summary="Download NAV Inntektsmelding XML",
    openapi_extra=KEY_READ,
)
async def download_inntektsmelding_xml(
    draft_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Download the NAV Inntektsmelding v1 XML (``Inntektsmelding_M``) for manual Altinn upload.

    GDPR safeguard: human browser sessions with ``ledger:write`` receive the
    employee's 11-digit ``arbeidstakerFnr`` ready for Altinn upload, whereas
    agent API keys and read-only viewers receive strictly masked ``fnr_masked``
    so raw national IDs never leak into AI chats. Returns 404
    ``inntektsmelding_not_found`` for other companies. Needs ``ledger:read``;
    keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    include_fnr = context.agent_key is None and has_permission(
        context.membership.role, Permission.LEDGER_WRITE
    )
    xml_str, filename = await service.export_inntektsmelding_xml(
        db,
        company=context.company,
        draft_id=draft_id,
        include_fnr=include_fnr,
    )
    return file_response(
        xml_str.encode("utf-8"),
        media_type="application/xml; charset=utf-8",
        filename=filename,
        fallback="inntektsmelding.xml",
        extra_headers={"Cache-Control": "private, no-store"},
    )


@router.get(
    "/companies/{company_id}/fravaer/inntektsmelding/{draft_id}/pdf",
    summary="Download NAV Inntektsmelding summary PDF",
    openapi_extra=KEY_READ,
)
async def download_inntektsmelding_pdf(
    draft_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Download a printable A4 summary PDF of the NAV Inntektsmelding draft.

    Pure-Python deterministic PDF containing zero employee fødselsnummer (GDPR)
    and no PDF password. Returns 404 ``inntektsmelding_not_found`` for other
    companies. Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    pdf_bytes, filename = await service.export_inntektsmelding_pdf(
        db,
        company=context.company,
        draft_id=draft_id,
    )
    return file_response(
        pdf_bytes,
        media_type=PDF_CONTENT_TYPE,
        filename=filename,
        fallback="inntektsmelding.pdf",
        extra_headers={"Cache-Control": "private, no-store"},
    )
